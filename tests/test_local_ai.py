"""Phase 2: does a model actually run? These tests answer with real HTTP, not a patched function.

A stub server on loopback speaks Ollama's `/api/generate` and `/api/tags` contract, so the requests
travel through `requests`, sockets and JSON parsing the way they do in production. What is proven:

* the configuration file the app loads — `.env` on a workstation, the committed
  `config/test_local_ai.env` under CI (see `ENV_FILE`) — selects local inference only and keeps the
  money controls intact, and that committed file carries no credential of any kind;
* the gateway's payload shape, response parsing, token capture and model identification;
* each failure mode reports itself as itself — model not installed, timeout, unreachable, empty,
  unparsable JSON (with the one repair retry), a malformed body;
* `LRP_AUTO_RUN_LLM_TASKS` and `LRP_OFFLINE_MODE` change what happens, not only what is written;
* an agent run carries `origin: AI_INFERENCE` into the roster, the model log and the audit trail,
  while its text stays a proposal: an unknown record code is fenced and a suggested question is
  stored `PROPOSED`;
* no credential crosses to the local endpoint, an error body cannot smuggle one into a log row, and
  a hosted endpoint configured but unselected is never contacted;
* inference costs nothing and leaves the INR 200 envelope and every approval gate untouched.

What these tests cannot show: that `qwen2.5:7b-instruct` is installed on this machine. The server
below answers because it was told to, not because a model inferred anything. Installing Ollama is
the operator's step; ``scripts/check_local_ai.py`` is what proves the same path against the real one.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from legalresearch.api import deps
from legalresearch.api.app import API_PREFIX, create_app
from legalresearch.config import PROJECT_ROOT, Settings
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import ApprovalState, SourceKind, VerificationStatus
from legalresearch.llm import agents
from legalresearch.llm.gateway import (
    JSON_REMINDER, LLMGateway, ModelUnavailable, call_summary, list_recent_calls,
    redact_endpoint_text,
)

MODEL = "qwen2.5:7b-instruct"
HUMAN = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}

#: Which configuration file the `.env`-shaped assertions below read.
#:
#: On a workstation this is the operator's own `.env`, which is the whole point: the file the app
#: really loads is the file that gets held to "local inference only, every money control intact".
#: A CI runner has no `.env` — and must not fabricate one in the workspace it is testing — so
#: `LRP_TEST_ENV_FILE` repoints the identical assertions at the committed, secret-free
#: `config/test_local_ai.env`. Nothing is skipped or softened: same keys, same expected values.
#:
#: Resolved through `os.environ` in this module rather than through `Settings`, so the isolation
#: `tests/conftest.py` sets up (no operator file visible to the rest of the suite) stays intact.
ENV_FILE = Path(os.environ.get("LRP_TEST_ENV_FILE") or (PROJECT_ROOT / ".env"))

#: The committed fixture, by path rather than through the resolver: the no-secrets guard below is a
#: statement about a file in the repository, and it must hold even on a workstation using its `.env`.
TEST_ENV_FILE = PROJECT_ROOT / "config" / "test_local_ai.env"

#: The outcome words an agent may report. Anything else means a new status escaped into the
#: dashboard, which is what `test_agent_roster.py` guards too — repeated here because this file
#: drives the roster with a model answering, a path those tests never take.
KNOWN_STATUSES = {"OK", "DETERMINISTIC", "LLM_ENRICHED", "LLM_ENHANCED", "PROPOSED", "NO_DATA",
                  "DRAFT", "DRAFT_UNREVIEWED", "ERROR"}


# ------------------------------------------------------------------ the stand-in server

class _Server(ThreadingHTTPServer):
    """A server whose scripted replies are set per test.

    ``handle_error`` is silenced because a timed-out client closes its socket while the handler is
    still asleep; that disconnect is the point of one test, not a fault in the harness.
    """

    daemon_threads = True

    def handle_error(self, request, client_address):  # noqa: ARG002
        pass


class _Handler(BaseHTTPRequestHandler):
    server_version = "StubOllama/1.0"

    def log_message(self, fmt, *args):  # silence per-request stderr noise
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:  # the client gave up; the test already has its answer
            pass

    def do_GET(self):  # noqa: N802 - required name
        self.server.seen.append(("GET", self.path, _headers(self.headers)))
        if self.path.startswith("/api/tags"):
            return self._send(200, _json_bytes({"models": [{"name": n} for n in self.server.tags]}),
                              "application/json")
        return self._send(404, _json_bytes({"error": "no such path"}), "application/json")

    def do_POST(self):  # noqa: N802 - required name
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except ValueError:
            payload = {"_unparsable": raw[:120].decode("utf-8", "replace")}
        self.server.seen.append(("POST", self.path, _headers(self.headers)))
        self.server.requests.append(payload)

        step = self.server.script.pop(0) if self.server.script else dict(self.server.default)
        if step.get("sleep"):
            time.sleep(step["sleep"])
        if "raw" in step:
            return self._send(step.get("status", 200),
                              str(step["raw"]).encode("utf-8"), "text/plain")
        reply = dict(step.get("json", {}))
        if "response" in reply or step.get("status", 200) < 400:
            reply.setdefault("model", payload.get("model", MODEL))
            reply.setdefault("done", True)
            reply.setdefault("done_reason", "stop")
            reply.setdefault("prompt_eval_count", 137)
            reply.setdefault("eval_count", 46)
        return self._send(step.get("status", 200), _json_bytes(reply), "application/json")


def _headers(message) -> dict:
    return {k.lower(): v for k, v in message.items()}


def _json_bytes(payload: dict) -> bytes:
    return json.dumps(payload).encode("utf-8")


def start_stub(*, script=None, tags=None, default_response="READY") -> _Server:
    server = _Server(("127.0.0.1", 0), _Handler)
    server.script = list(script or [])
    server.tags = list(tags if tags is not None else [MODEL])
    server.default = {"json": {"response": default_response}}
    server.requests = []
    server.seen = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def stub_url(server: _Server) -> str:
    return f"http://127.0.0.1:{server.server_address[1]}"


def dead_url() -> str:
    """A loopback address that refuses connections: the "Ollama is not running" case.

    A fixed port cannot be used for this. Whatever happens to be listening there decides whether the
    gateway sees a refusal or a socket that answers nothing, and those are two different reported
    failures — UNREACHABLE against TIMEOUT — so a chosen port would make the test prove whichever
    accident the machine allows. Binding an ephemeral port and releasing it guarantees the refusal.
    """
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return f"http://127.0.0.1:{port}"


def json_reply(payload: dict) -> dict:
    """A reply shaped the way a model shaped for JSON output answers: an object as the text."""
    return {"json": {"response": json.dumps(payload)}}


def text_reply(text: str) -> dict:
    return {"json": {"response": text}}


@pytest.fixture
def stub():
    server = start_stub()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def model_settings(tmp_path: Path, server_url: str, **overrides) -> Settings:
    """Local inference against the stub, with the money controls the brief fixes in place."""
    base = dict(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "local.db",
        upload_dir=tmp_path / "data" / "uploads",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "out",
        export_dir=tmp_path / "out" / "exports",
        log_dir=tmp_path / "logs",
        offline_mode=False,
        allow_paid_apis=False,
        require_approval_for_any_paid_call=True,
        max_single_paid_call_inr=0.0,
        default_project_budget_inr=200.0,
        default_paid_api_budget_inr=0.0,
        llm_backend="ollama",
        ollama_base_url=server_url,
        ollama_model=MODEL,
        ollama_timeout_seconds=5,
        llm_max_output_tokens=1400,
        llm_temperature=0.15,
        auto_run_llm_tasks=True,
        allow_manuscript_text_to_external_llm=False,
        api_require_key=False,
    )
    return Settings(**{**base, **overrides})


@pytest.fixture
def env(tmp_path, stub):
    """An app wired to the stub: same routes, same gateway, one fake model at the end of it."""
    saved = (db_base._engine, db_base._SessionFactory)
    settings = model_settings(tmp_path, stub_url(stub))
    engine = set_engine_for_url(settings.database_url)
    init_schema(engine, with_fts=False)
    settings.ensure_dirs()
    app = create_app(settings=settings)

    def _session(request: Request):
        with session_scope() as db:
            request.state.db_session = db
            yield db

    app.dependency_overrides[deps.db_session] = _session
    try:
        with TestClient(app) as client:
            client.headers.update(HUMAN)
            yield client, settings, stub
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def project(env):
    client = env[0]
    r = client.post(f"{API_PREFIX}/projects", json={
        "title": "Attribution for Agentic AI in Indian Digital Lending",
        "research_problem": "Who is answerable when an AI agent acts inside a lending chain?",
        "jurisdiction": "India",
        "code": "LOCALAI-1",
    })
    assert r.status_code == 201, r.text
    return r.json()["project"]["code"]


@pytest.fixture
def with_source(env, project):
    """One known record code, so `fence_codes` has an allow-list to fence against."""
    with session_scope() as db:
        pid = db.query(models.ResearchProject).filter_by(code=project).first().id
        db.add(models.ResearchSource(
            project_id=pid, code="SRC-9001", dedupe_key="localai:SRC-9001",
            kind=SourceKind.SCHOLARLY_PUBLICATION, source_type="ACADEMIC_ARTICLE",
            title="Accountability Chains in Automated Lending", year=2024,
            normalised_title="accountability chains in automated lending",
            jurisdiction="India", verification_status=VerificationStatus.NOT_VERIFIED,
        ))
        db.commit()
    return "SRC-9001"


def gateway_for(settings: Settings) -> LLMGateway:
    return LLMGateway(None, None, settings)


# ============================================================ the .env file itself (§2, §8)

def test_the_populated_env_file_selects_local_inference_only():
    """The mandatory deliverable: read the file the app reads, and check what it says."""
    env_file = ENV_FILE
    assert env_file.exists(), "a populated configuration file is required, not only .env.example"
    s = Settings(_env_file=env_file)
    assert s.llm_backend == "ollama"
    assert s.ollama_base_url == "http://127.0.0.1:11434"
    assert s.ollama_model == MODEL
    assert s.ollama_timeout_seconds == 600
    assert s.llm_max_output_tokens == 1400
    assert s.llm_temperature == 0.15
    assert s.auto_run_llm_tasks is True
    assert s.allow_manuscript_text_to_external_llm is False
    assert s.offline_mode is False


def test_the_populated_env_file_keeps_every_money_control():
    s = Settings(_env_file=ENV_FILE)
    assert s.currency == "INR"
    assert s.default_project_budget_inr == 200.0
    assert s.default_paid_api_budget_inr == 0.0
    assert s.allow_paid_apis is False
    assert s.require_approval_for_any_paid_call is True
    assert s.max_single_paid_call_inr == 0.0
    assert s.spend_warning_threshold == 0.8
    assert s.paid_providers_enabled() == []
    # Consent-gated sources stay off until a person switches them on.
    assert s.enable_consensus is False
    assert s.enable_courtlistener is False
    assert s.enable_zotero is False


#: Both files are checked under the name they carry, so a defect still names the file it lives in.
#: Only the `.env` entry follows the resolver; the example file is a repository artifact either way.
DOTENV_FILES = [(".env", ENV_FILE), (".env.example", PROJECT_ROOT / ".env.example")]


@pytest.mark.parametrize("name, path", DOTENV_FILES)
def test_no_variable_in_the_dotenv_files_names_a_setting_that_does_not_exist(name, path):
    """A setting the class does not have is a comment, not a configuration.

    Catching it here is cheaper than discovering it in production: `extra="ignore"` means an
    invented or renamed variable is dropped without a sound, so a typo would silently leave the
    default in force while the file claimed otherwise.
    """
    text = path.read_text(encoding="utf-8")
    fields = {f.lower() for f in Settings.model_fields}
    unknown = []
    for line in text.splitlines():
        if line.lstrip().startswith("#") or "=" not in line:
            continue
        key = line.split("=", 1)[0].strip()
        if not key.startswith("LRP_"):
            unknown.append(f"{key}: not prefixed")
        elif key[4:].lower() not in fields:
            unknown.append(key)
    assert unknown == [], f"undeclared setting in {name}: {unknown}"


@pytest.mark.parametrize("name, path", DOTENV_FILES)
def test_the_llm_block_has_no_duplicate_keys(name, path):
    text = path.read_text(encoding="utf-8")
    keys = [line.split("=", 1)[0].strip() for line in text.splitlines()
            if not line.lstrip().startswith("#") and line.strip()]
    assert len(keys) == len(set(keys)), f"duplicated setting in {name}: " \
                                        f"{sorted({k for k in keys if keys.count(k) > 1})}"


def test_the_comma_separated_upload_list_loads(monkeypatch):
    """The regression this phase found: a natural `.env` list used to crash settings loading.

    pydantic-settings JSON-decodes a tuple field out of the dotenv source and raises before any
    validator runs, so `LRP_ALLOW_UPLOAD_EXTENSIONS=.pdf,.docx` was fatal for anyone who copied the
    example file.
    """
    monkeypatch.setenv("LRP_ALLOW_UPLOAD_EXTENSIONS", ".pdf, .DOCX ,docx")
    assert Settings().allow_upload_extensions == (".docx", ".pdf")
    monkeypatch.setenv("LRP_ALLOW_UPLOAD_EXTENSIONS", "pdf txt")
    assert Settings().allow_upload_extensions == (".pdf", ".txt")
    monkeypatch.setenv("LRP_ALLOW_UPLOAD_EXTENSIONS", '[".ris", "bib"]')
    assert Settings().allow_upload_extensions == (".bib", ".ris")
    assert Settings(allow_upload_extensions=["PDF"]).allow_upload_extensions == (".pdf",)


def test_the_real_env_file_does_not_break_settings_construction():
    """`create_app()` and `get_settings()` both build Settings with no arguments."""
    from legalresearch.config import Settings as S

    assert S(_env_file=ENV_FILE).allow_upload_extensions
    assert S(_env_file=PROJECT_ROOT / ".env.example").llm_backend == "none", \
        "the example file keeps the no-model default; only the operator's .env opts in"


def test_process_environment_beats_the_dotenv_file(monkeypatch):
    monkeypatch.setenv("LRP_OLLAMA_MODEL", "tinyllama:1.1b")
    assert Settings(_env_file=ENV_FILE).ollama_model == "tinyllama:1.1b"


def test_the_committed_test_configuration_carries_no_credential():
    """`config/test_local_ai.env` is committed, so it must be publishable in every direction.

    The suite is allowed to read a real configuration file, and CI needs one; what it must not need
    is the operator's secrets. This is the guard that keeps the substitution honest: any key that
    exists to hold a secret stays empty, and no value anywhere looks like a token someone pasted.
    The operator's own `.env` is not checked here — it is expected to hold secrets and is not
    committed.
    """
    text = TEST_ENV_FILE.read_text(encoding="utf-8")
    # Suffixes, not substrings: `Settings.public_dict()` masks on containment, which is right for a
    # display path and wrong here — `LRP_LLM_MAX_OUTPUT_TOKENS` and `LRP_API_REQUIRE_KEY` name a
    # count and a switch, not a secret. A key whose *name* ends in one of these holds a credential.
    secret_suffixes = ("_API_KEY", "_ACCESS_KEY", "_API_TOKEN", "_TOKEN", "_SECRET", "_PASSWORD",
                       "_PASSWD", "_CREDENTIAL", "_PRIVATE_KEY")
    filled = []
    for line in text.splitlines():
        if line.lstrip().startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        key = key.upper()
        if key.endswith(secret_suffixes) or key == "LRP_RESEARCHER_EMAIL":
            if value:
                filled.append(key)
        assert not value.startswith(("sk-", "ghp_", "Bearer ")), f"pasted credential in {key}"
        assert "://" not in value or value.split("://", 1)[1].split("@")[0].startswith(
            ("127.0.0.1", "localhost")), f"non-loopback endpoint in the committed file: {line}"
    assert filled == [], f"committed configuration names a secret: {filled}"


# ================================================== transport against a speaking endpoint

def test_a_generate_call_returns_model_text_and_its_token_counts(tmp_path, stub):
    stub.script = [text_reply("READY")]
    result = gateway_for(model_settings(tmp_path, stub_url(stub))).complete(
        "Reply with exactly one word: READY", purpose="unit-probe", agent="test")
    assert result.status == "OK" and result.ok
    assert result.text == "READY"
    assert result.backend == "ollama" and result.model == MODEL
    assert (result.input_tokens, result.output_tokens) == (137, 46)
    assert result.attempts == 1 and not result.repaired_json and not result.external
    assert stub.requests and stub.requests[0]["prompt"] == "Reply with exactly one word: READY"


def test_the_request_body_matches_the_ollama_contract(tmp_path, stub):
    gateway_for(model_settings(tmp_path, stub_url(stub))).complete(
        "Q", system="S", purpose="p", agent="a", max_tokens=111, temperature=0.4)
    body = stub.requests[0]
    assert body["model"] == MODEL
    assert body["prompt"] == "Q"
    assert body["system"] == "S"
    assert body["stream"] is False
    assert body["options"]["num_predict"] == 111
    assert body["options"]["temperature"] == 0.4
    assert body["options"]["num_ctx"] == 8192
    method, path, _ = stub.seen[-1]
    assert (method, path) == ("POST", "/api/generate")


def test_the_default_system_prompt_carries_the_non_negotiables(tmp_path, stub):
    gateway_for(model_settings(tmp_path, stub_url(stub))).complete("Q", purpose="p", agent="a")
    system = stub.requests[0]["system"]
    assert "never invent" in system and "INSUFFICIENT_EVIDENCE" in system


def test_no_credential_header_reaches_the_local_endpoint(tmp_path, stub):
    """The key belongs to the hosted endpoint. A loopback call must not carry it."""
    settings = model_settings(tmp_path, stub_url(stub),
                              openai_compatible_api_key="sk-NEVER-FOR-OLLAMA",
                              api_access_key="portal-key")
    gateway_for(settings).complete("Q", purpose="p", agent="a")
    for _, _, headers in stub.seen:
        assert "authorization" not in headers, headers
        assert not any("key" in k.lower() and v for k, v in headers.items()), headers


def test_a_missing_model_is_reported_with_the_exact_pull_command(tmp_path, stub):
    stub.script = [{"status": 404, "json": {"error": "model not found"}}]
    result = gateway_for(model_settings(tmp_path, stub_url(stub))).complete(
        "Q", purpose="p", agent="a")
    assert result.status == "NO_MODEL"
    assert not result.ok and result.fallback_used
    assert f"ollama pull {MODEL}" in result.fallback_reason
    assert result.text == "", "a failed inference must not leave text behind"


def test_a_slow_model_times_out_and_claims_no_text(tmp_path, stub):
    stub.script = [{"sleep": 1.2, "json": {"response": "too late"}}]
    # A sub-second timeout is not something an operator configures, so this bypasses the int field
    # rather than widening it: what is under test is the transport's reaction to a slow answer.
    settings = model_settings(tmp_path, stub_url(stub)).model_copy(
        update={"ollama_timeout_seconds": 0.2})
    result = gateway_for(settings).complete("Q", purpose="p")
    assert result.status == "TIMEOUT"
    assert "did not answer within 0.2s" in result.fallback_reason
    assert not result.text and result.fallback_used


def test_an_unreachable_endpoint_is_not_reported_as_an_answer(tmp_path):
    dead = model_settings(tmp_path, dead_url())
    result = gateway_for(dead).complete("Q", purpose="p", agent="a")
    assert result.status == "UNREACHABLE"
    assert "ollama serve" in result.fallback_reason
    assert not result.text, "a connection that never opened produced nothing to show"


def test_an_uninstalled_server_says_so_through_describe(tmp_path, stub):
    stub.tags = ["llama3:latest"]
    info = gateway_for(model_settings(tmp_path, stub_url(stub))).describe()
    assert info["backend"] == "ollama"
    assert info["model"] == MODEL
    assert info["available"] is True, "the endpoint answers, so the gateway says it is up"
    assert info["external"] is False and info["auto_run"] is True
    assert "timeout_seconds" in info and info["timeout_seconds"] == 5


def test_a_dead_endpoint_is_described_as_unusable_with_a_fix(tmp_path):
    info = gateway_for(model_settings(tmp_path, dead_url())).describe()
    assert info["available"] is False
    assert "ollama serve" in info["reason"]
    assert "ollama pull" in info["how_to_enable"]


def test_an_empty_reply_is_recorded_as_empty(tmp_path, stub):
    stub.script = [{"json": {"response": "", "done_reason": "length"}}]
    result = gateway_for(model_settings(tmp_path, stub_url(stub))).complete("Q", purpose="p")
    assert result.status == "EMPTY" and not result.ok


def test_a_malformed_body_is_an_error_not_a_crash(tmp_path, stub):
    stub.script = [{"raw": "<html>gateway blew up</html>"}]
    result = gateway_for(model_settings(tmp_path, stub_url(stub))).complete("Q", purpose="p")
    assert result.status == "ERROR" and not result.text


def test_prose_instead_of_json_gets_one_repair_retry_then_bad_json(tmp_path, stub):
    """§4: invalid JSON is handled with a controlled retry, and the retry is visible."""
    stub.script = [text_reply("I think the answer is that liability settles on the deployer."),
                   text_reply("Still prose, still not JSON.")]
    result = gateway_for(model_settings(tmp_path, stub_url(stub))).complete(
        "Give me JSON", expects_json=True, purpose="p", agent="a")
    assert result.status == "BAD_JSON"
    assert not result.data
    assert result.attempts == 2 and result.repaired_json
    assert len(stub.requests) == 2
    assert stub.requests[1]["prompt"].endswith(JSON_REMINDER.strip())
    assert result.text.startswith("Still prose"), "the reply is kept so a human can read it"


def test_a_fenced_json_reply_is_parsed_without_a_retry(tmp_path, stub):
    stub.script = [text_reply("Here you go:\n```json\n{\"answer\": \"yes\"}\n```\nHope that helps.")]
    result = gateway_for(model_settings(tmp_path, stub_url(stub))).complete(
        "Q", expects_json=True, purpose="p")
    assert result.status == "OK" and result.data == {"answer": "yes"}
    assert result.attempts == 1 and not result.repaired_json
    assert len(stub.requests) == 1


def test_a_second_parsable_attempt_is_credited_as_repaired(tmp_path, stub):
    stub.script = [text_reply("not json at all"), json_reply({"answer": "second time"})]
    result = gateway_for(model_settings(tmp_path, stub_url(stub))).complete(
        "Q", expects_json=True, purpose="p")
    assert result.status == "OK" and result.data == {"answer": "second time"}
    assert result.repaired_json and result.attempts == 2


def test_allow_fallback_false_raises_the_typed_failure(tmp_path, stub):
    stub.script = [{"status": 404, "json": {"error": "model not found"}}]
    with pytest.raises(ModelUnavailable) as raised:
        gateway_for(model_settings(tmp_path, stub_url(stub))).complete(
            "Q", purpose="p", allow_fallback=False)
    assert raised.value.status == "NO_MODEL"


def test_the_same_prompt_is_served_from_cache_once(tmp_path, stub):
    gw = gateway_for(model_settings(tmp_path, stub_url(stub)))
    first = gw.complete("Repeatable question", purpose="p", agent="a")
    second = gw.complete("Repeatable question", purpose="p", agent="a")
    assert first.status == "OK" and second.cached
    assert second.status == "OK" and second.text == first.text
    assert len(stub.requests) == 1, "a cached answer must not call the model again"


# ============================================================== the gates that must hold

def test_auto_run_llm_tasks_false_stops_the_pipeline_not_the_researcher(tmp_path, stub):
    """§6: the setting has to control behaviour, and control only the unattended half."""
    gw = gateway_for(model_settings(tmp_path, stub_url(stub), auto_run_llm_tasks=False))
    unattended = gw.complete("Q1", purpose="pipeline", agent="a")
    assert unattended.status == "BLOCKED" and not unattended.text
    assert "LRP_AUTO_RUN_LLM_TASKS=false" in unattended.fallback_reason
    assert stub.requests == [], "the refusal happens before anything is sent"

    attended = gw.complete("Q2", purpose="a person pressed run", agent="a", attended=True)
    assert attended.status == "OK"
    assert len(stub.requests) == 1


def test_a_cached_answer_is_not_a_back_door_around_the_auto_run_switch(tmp_path, stub):
    """The ordering defect: a stored model reply must not satisfy a step that may not use models."""
    settings = model_settings(tmp_path, stub_url(stub))
    gateway_for(settings).complete("Same prompt", purpose="p", agent="a", attended=True)
    assert len(stub.requests) == 1

    switched_off = gateway_for(settings.model_copy(update={"auto_run_llm_tasks": False}))
    result = switched_off.complete("Same prompt", purpose="p", agent="a")
    assert result.status == "BLOCKED" and not result.text
    assert not result.cached


def test_offline_mode_serves_the_cache_because_no_prompt_leaves_the_machine(tmp_path, stub):
    settings = model_settings(tmp_path, stub_url(stub))
    first = gateway_for(settings).complete("Stored prompt", purpose="p", agent="a", attended=True)
    offline = gateway_for(settings.model_copy(update={"offline_mode": True}))
    result = offline.complete("Stored prompt", purpose="p", agent="a", attended=True)
    assert first.status == "OK"
    assert result.cached and result.text == first.text
    assert len(stub.requests) == 1


def test_offline_mode_sends_no_prompt_even_when_attended(tmp_path, stub):
    gw = gateway_for(model_settings(tmp_path, stub_url(stub), offline_mode=True))
    result = gw.complete("Q", purpose="p", agent="a", attended=True)
    assert result.status == "BLOCKED" and "offline mode" in result.fallback_reason
    assert stub.requests == []


def test_backend_none_stays_deterministic_and_says_which(tmp_path, stub):
    gw = gateway_for(model_settings(tmp_path, stub_url(stub), llm_backend="none"))
    result = gw.complete("Q", purpose="p", agent="a", attended=True)
    assert result.status == "BLOCKED"
    assert "LRP_LLM_BACKEND=none" in result.fallback_reason
    assert stub.requests == []


def test_a_hosted_backend_is_still_refused_without_a_key(tmp_path, stub):
    gw = gateway_for(model_settings(tmp_path, stub_url(stub), llm_backend="openai_compatible",
                                    openai_compatible_base_url="", openai_compatible_api_key=""))
    result = gw.complete("Q", purpose="p", agent="a", attended=True)
    assert result.status == "BLOCKED"
    assert "base URL or API key is missing" in result.fallback_reason


def test_manuscript_text_is_not_pushed_to_a_hosted_endpoint(tmp_path, stub):
    """The gate that matters for confidentiality: local is fine, hosted needs an explicit yes."""
    hosted = model_settings(tmp_path, stub_url(stub), llm_backend="ollama",
                            ollama_base_url="http://model.example.test:11434",
                            openai_compatible_api_key="sk-shape-only",
                            openai_compatible_base_url="https://api.example.test/v1",
                            openai_compatible_model="gpt-shape")
    gw = gateway_for(hosted)
    result = gw.complete("[MANUSCRIPT] draft text", purpose="p", agent="a",
                         includes_manuscript_text=True, attended=True)
    assert result.status == "BLOCKED"
    assert "requires LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM" in result.fallback_reason
    assert gw.describe()["external"] is True


# ======================================== a hosted model, and how its cost is declared

class _OpenAIReply:
    """A transport-shaped stand-in for a hosted reply: the body arrives as bytes, as it does live."""

    status_code = 200
    headers = {"Content-Type": "application/json"}
    _payload = {"choices": [{"message": {"content": "READY"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 1},
                "model": "free-model"}
    content = json.dumps(_payload).encode("utf-8")

    def json(self) -> dict:
        return dict(self._payload)


def _hosted_settings(settings: Settings, *, free_tier: bool) -> Settings:
    return settings.model_copy(update={
        "llm_backend": "openai_compatible",
        "openai_compatible_base_url": "https://api.example.test/v1",
        "openai_compatible_api_key": "key-supplied-by-the-operator",
        "openai_compatible_model": "free-model",
        "openai_compatible_free_tier": free_tier,
    })


def test_a_declared_free_hosted_tier_runs_without_paid_approval(env, project, monkeypatch):
    """A no-cost key is not a paid call: it clears the cost gate and books zero rupees."""
    _, settings, _ = env
    hosted = _hosted_settings(settings, free_tier=True)
    posted: list[tuple[str, dict]] = []

    def post(url, **kwargs):
        posted.append((str(url), kwargs))
        return _OpenAIReply()

    monkeypatch.setattr("requests.post", post)
    with session_scope() as db:
        pid = db.query(models.ResearchProject).filter_by(code=project).first().id
        result = LLMGateway(db, pid, hosted).complete("Reply with READY", purpose="test",
                                                      agent="hosted", attended=True)
        assert result.status == "OK" and result.text == "READY"
        assert result.external is True
        row = db.query(models.LlmCall).filter_by(status="OK").one()
        assert float(row.cost_inr or 0.0) == 0.0
    assert posted and posted[0][0] == "https://api.example.test/v1/chat/completions"
    assert posted[0][1]["headers"]["Authorization"].startswith("Bearer ")
    assert LLMGateway(None, None, hosted).describe()["free_tier"] is True


def test_a_hosted_endpoint_not_declared_free_stays_paid_gated(env, project, monkeypatch):
    """No free-tier declaration means OPTIONAL_PAID, which the INR 0 paid budget refuses."""
    _, settings, _ = env
    hosted = _hosted_settings(settings, free_tier=False)
    posted: list[str] = []

    def post(url, **kwargs):  # pragma: no cover - it must never be reached
        posted.append(str(url))
        raise AssertionError("a paid endpoint was called with paid APIs disabled")

    monkeypatch.setattr("requests.post", post)
    with session_scope() as db:
        pid = db.query(models.ResearchProject).filter_by(code=project).first().id
        result = LLMGateway(db, pid, hosted).complete("Reply with READY", purpose="test",
                                                      agent="hosted", attended=True)
    assert result.status == "BLOCKED"
    assert "paid APIs are disabled" in result.fallback_reason
    assert posted == []


def test_an_approved_paid_hosted_call_books_estimate_and_actual(
        env, project, monkeypatch):
    """A human-approved paid completion consumes its approval and reconciles estimate vs actual."""
    from legalresearch.cost.ledger import CostController
    from legalresearch.domain.enums import ApprovalGate
    from legalresearch.services import projects

    _, settings, _ = env
    hosted = _hosted_settings(settings, free_tier=False).model_copy(update={
        "allow_paid_apis": True, "max_single_paid_call_inr": 1000.0})
    monkeypatch.setattr("legalresearch.cost.ledger.get_settings", lambda: hosted)
    monkeypatch.setattr("requests.post", lambda url, **kwargs: _OpenAIReply())
    with session_scope() as db:
        row = db.query(models.ResearchProject).filter_by(code=project).first()
        row.paid_api_approved = True
        row.paid_api_budget_inr = 100.0
        approval = projects.request_approval(
            db, row.id, ApprovalGate.PAID_API_SPEND,
            subject_type="provider", subject_id="openai_compatible",
            estimated_cost_inr=50.0)
        projects.decide_approval(db, approval.id, approve=True, decided_by="Prof. Rao")
        db.flush()

        result = LLMGateway(db, row.id, hosted).complete(
            "Reply with READY", purpose="test", agent="hosted", attended=True)
        assert result.status == "OK" and result.text == "READY"
        db.refresh(approval)
        assert approval.consumed_at is not None

        entries = db.query(models.CostEntry).filter_by(project_id=row.id).all()
        by_direction = {entry.direction: entry for entry in entries}
        assert "ESTIMATE" in by_direction and "SPEND" in by_direction
        estimate = by_direction["ESTIMATE"]
        spend = by_direction["SPEND"]
        assert estimate.settled is True
        assert spend.amount_inr == pytest.approx(0.0036)  # 6 reported tokens * rate
        assert spend.approval_id == approval.id
        assert "actual 0.0036" in estimate.notes
        assert "variance +0.0012" in estimate.notes
        summary = CostController(db, row.id).summary()
        assert summary.spent_inr == pytest.approx(0.0036)
        assert summary.estimated_inr == 0.0


def test_a_free_tier_does_not_unlock_manuscript_text(env, project):
    """Cheap is not the same as permitted: the upload gate is independent of the price."""
    _, settings, _ = env
    hosted = _hosted_settings(settings, free_tier=True)
    with session_scope() as db:
        pid = db.query(models.ResearchProject).filter_by(code=project).first().id
        result = LLMGateway(db, pid, hosted).complete(
            "[MANUSCRIPT] a draft paragraph", purpose="draft", agent="writer",
            includes_manuscript_text=True, attended=True)
    assert result.status == "BLOCKED"
    assert "requires LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM" in result.fallback_reason


# ================================================ what a call costs, and what it must not

def test_inference_spends_nothing_and_leaves_the_budget_intact(env, project):
    client = env[0]

    def budget() -> tuple[float, float, bool]:
        with session_scope() as db:
            row = db.query(models.ResearchProject).filter_by(code=project).first()
            return (float(row.budget_max_inr), float(row.budget_spent_inr),
                    bool(row.paid_api_approved))

    before = budget()
    assert before == (200.0, 0.0, False)

    r = client.post(f"{API_PREFIX}/projects/{project}/agents/topic_discovery/run", json={})
    assert r.status_code == 200, r.text

    assert budget() == before, "a local model call must not move the money"
    with session_scope() as db:
        pid = db.query(models.ResearchProject).filter_by(code=project).first().id
        assert db.query(models.ApiUsage).filter_by(project_id=pid).count() == 0
        calls = db.query(models.LlmCall).filter_by(project_id=pid).all()
        assert calls and all(float(c.cost_inr or 0) == 0.0 for c in calls)


def test_ai_runs_never_decide_a_gate_or_sign_a_human_asking(env, project, stub):
    """§8: an agent may put a question in front of a person; it may not answer it.

    Opening a gate is the correct handoff — that is how the researcher is told a decision is waiting —
    so the invariant is about the *decision*, not about the row count: nothing leaves this run approved,
    rejected or expired, and no machine is recorded as the one who decided.
    """
    stub.default = json_reply({"candidates": [], "research_questions": [], "delegations": [],
                               "stop_conditions": [], "notes": "stub"})
    client = env[0]
    client.post(f"{API_PREFIX}/projects/{project}/agents/research_director/run", json={})
    client.post(f"{API_PREFIX}/projects/{project}/agents/run-all", json={})

    decided = {ApprovalState.APPROVED.value, ApprovalState.REJECTED.value,
               ApprovalState.EXPIRED.value}
    with session_scope() as db:
        pid = db.query(models.ResearchProject).filter_by(code=project).first().id
        rows = db.query(models.ApprovalRecord).filter_by(project_id=pid).all()
        assert not [r for r in rows if str(r.state) in decided], "an agent decided something"
        for row in rows:
            assert row.state == ApprovalState.PENDING.value, (row.gate, row.state)
            assert not row.decided_by_user_id and row.decided_at is None, row.gate
            assert not str(row.decision_note or "").startswith("auto"), row.gate
        claims = db.query(models.ExtractedClaim).filter_by(project_id=pid).all()
        assert not [c for c in claims if str(c.verification_status) != str(
            VerificationStatus.NOT_VERIFIED)], "nothing self-verifies"


def test_an_error_body_cannot_put_a_key_in_the_log(env, project, stub):
    """Providers echo their own headers in error payloads; the log row must not repeat them."""
    stub.script = [{"status": 401,
                    "json": {"error": "bad credentials",
                             "authorization": "Bearer sk-REAL-LOOKING-VALUE-1234567890"}}]
    r = env[0].post(f"{API_PREFIX}/projects/{project}/agents/topic_discovery/run", json={})
    assert r.status_code == 200
    assert r.json()["output"]["model"]["status"] == "ERROR"
    with session_scope() as db:
        pid = db.query(models.ResearchProject).filter_by(code=project).first().id
        row = db.query(models.LlmCall).filter_by(project_id=pid).order_by(
            models.LlmCall.id.desc()).first()
        assert row is not None and row.status == "ERROR"
        assert "sk-REAL-LOOKING-VALUE" not in (row.error or "")
        assert "***redacted***" in (row.error or "")


def test_redaction_covers_the_shapes_a_provider_actually_uses():
    for sample, needle in (
        ('{"api_key": "abc123456"}', "abc123456"),
        ("Authorization: Bearer xyzzy12345", "xyzzy12345"),
        ("token=abcdefghijklmnop", "abcdefghijklmnop"),
    ):
        scrubbed = redact_endpoint_text(sample)
        assert needle not in scrubbed, scrubbed
        assert "***redacted***" in scrubbed


def test_redaction_leaves_an_ordinary_message_alone():
    assert redact_endpoint_text("model qwen2.5:7b-instruct is not installed") == \
        "model qwen2.5:7b-instruct is not installed"


# =========================================== the model log, the roster, and what they admit

def test_calls_land_in_the_model_log_with_their_origin(env, project, stub):
    """One row per call, each saying whether a model wrote the answer or the code did."""
    stub.script = [json_reply({"candidates": []})]
    attended = env[0].post(f"{API_PREFIX}/projects/{project}/agents/topic_discovery/run", json={})
    assert attended.status_code == 200

    refused = env[1].model_copy(update={"auto_run_llm_tasks": False})
    with session_scope() as db:
        pid = db.query(models.ResearchProject).filter_by(code=project).first().id
        agents.run_agent("topic_discovery", db, pid, settings=refused, commit=True)

    with session_scope() as db:
        pid = db.query(models.ResearchProject).filter_by(code=project).first().id
        rows = list_recent_calls(db, pid, limit=20)
        summary = call_summary(db, pid)

    by_status = {r["status"]: r["origin"] for r in rows}
    assert by_status.get("OK") == "AI_INFERENCE"
    assert by_status.get("BLOCKED") == "DETERMINISTIC_FALLBACK"
    assert summary["ai_derived"] >= 1 and summary["fallbacks"] >= 1
    assert summary["cost_inr"] == 0.0 and summary["external_uploads"] == 0
    assert summary["input_tokens"] >= 137 and summary["output_tokens"] >= 46
    assert MODEL in summary["models"]
    assert all(r["cost_inr"] == 0.0 for r in rows)
    assert all("latency_ms" in r and "attempts" in r for r in rows)


def test_the_roster_reports_where_each_answer_came_from(env, project):
    r = env[0].get(f"{API_PREFIX}/projects/{project}/agents")
    assert r.status_code == 200
    body = r.json()
    assert len(body["agents"]) == 12
    assert all(a["origin"] for a in body["agents"])
    assert body["model"]["backend"] == "ollama"
    assert body["model"]["model"] == MODEL
    assert body["model"]["external"] is False
    assert body["model"]["auto_run"] is True


def test_an_agent_run_through_the_api_is_labelled_as_ai_inference(env, project, stub):
    stub.default = json_reply({"candidates": [], "notes": "stub"})
    r = env[0].post(f"{API_PREFIX}/projects/{project}/agents/topic_discovery/run",
                    json={"payload": {}, "actor": "Meera Krishnan"})
    assert r.status_code == 200, r.text
    body = r.json()
    model = body["output"]["model"]
    assert body["machine_derived"]
    assert model["origin"] == "AI_INFERENCE"
    assert model["backend"] == "ollama" and model["attended"] is True
    assert model["model"] == MODEL
    assert body["output"]["requires_human_review"] is True
    assert body["output"]["status"] in {"OK", "LLM_ENRICHED", "PROPOSED", "DRAFT", "NO_DATA",
                                        "DETERMINISTIC"}

    log = env[0].get(f"{API_PREFIX}/projects/{project}/model-log").json()
    assert log["calls"][0]["origin"] == "AI_INFERENCE"
    assert log["legend"]["AI_INFERENCE"] == "a model answered this call"
    # The log sizes a prompt and fingerprints it; it never stores the text, because the prompt is where
    # the researcher's own words sit. Checked per row: the legend is allowed to use the word "prompt".
    for row in log["calls"]:
        assert "prompt" not in row, sorted(row)
        assert "prompt_chars" in row
        assert not [k for k, v in row.items()
                    if isinstance(v, str) and len(v) > 300], sorted(row)


def test_model_text_reaches_stored_state_as_a_proposal_only(env, project, stub):
    """§4 + §8: the reply is used, and it is used as a suggestion."""
    stub.script = [json_reply({
        "research_questions": [{
            "question": "Which entity in an agentic lending chain bears the duty to disclose the "
                        "model's role to the borrower?",
            "type": "doctrinal",
            "why_it_matters": "It decides who the regulator addresses.",
        }],
        "working_thesis": {"statement": "Liability follows deployment control.", "confidence": "low"},
        "delegations": [{"agent": "academic_literature", "task": "collect the literature"}],
        "stop_conditions": ["stop when new queries only duplicate"],
    })]
    r = env[0].post(f"{API_PREFIX}/projects/{project}/agents/research_director/run", json={})
    assert r.status_code == 200, r.text
    out = r.json()["output"]
    assert out["status"] == "LLM_ENRICHED"
    assert out["model"]["origin"] == "AI_INFERENCE"

    with session_scope() as db:
        pid = db.query(models.ResearchProject).filter_by(code=project).first().id
        rows = db.query(models.ResearchQuestion).filter_by(project_id=pid).all()
        assert len(rows) == 1
        assert rows[0].status == "PROPOSED"
        assert str(rows[0].answer_state) == "PENDING"
        assert db.query(models.ProjectDecision).filter_by(project_id=pid).count() == 1


def test_an_invented_record_code_in_model_output_is_fenced(env, project, with_source, stub):
    stub.script = [json_reply({"candidates": [{
        "working_title": "Disclosure duties inside agentic lending",
        "supported_by_records": [with_source, "REC-9999"],
    }]})]
    with session_scope() as db:
        pid = db.query(models.ResearchProject).filter_by(code=project).first().id
        out = agents.run_agent("topic_discovery", db, pid, settings=env[1],
                               attended=True).as_dict()
    assert out["model"]["origin"] == "AI_INFERENCE"
    assert "REC-9999" in out["invented_references"]
    assert "REC-9999" not in json.dumps(out["data"])
    assert with_source in json.dumps(out["data"]), "a real code must survive the fence"


def test_the_roster_runs_in_order_and_records_each_outcome(env, project, stub):
    """No agent's failure may hide another's, and none of them may report success without a call."""
    stub.default = json_reply({"candidates": [], "research_questions": [], "delegations": [],
                               "stop_conditions": [], "notes": "stub"})
    r = env[0].post(f"{API_PREFIX}/projects/{project}/agents/run-all", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert sorted(body["results"]) == sorted(agents.ORDER)
    assert body["errored"] == []
    assert all(v["status"] in KNOWN_STATUSES for v in body["results"].values())
    assert body["model"]["backend"] == "ollama"
    # Every agent must say where its answer came from, and the ones that did not reach the model must
    # be able to explain it: an agent with nothing in the project to read returns before it asks, so
    # a bare "deterministic" next to a working local model is only honest if the status also says NO_DATA.
    origins = body["origins"]
    assert sum(len(v) for v in origins.values()) == len(agents.ORDER), origins
    assert origins.get("AI_INFERENCE"), "a configured local model must answer somewhere in the roster"
    assert set(origins) <= {"AI_INFERENCE", "MODEL_CACHE_HIT", "DETERMINISTIC",
                            "DETERMINISTIC_FALLBACK"}, origins
    for name, out in body["results"].items():
        assert out["model"]["origin"] in origins, (name, out["model"])
        assert name in origins[out["model"]["origin"]], (name, out["model"]["origin"])
        if out["model"]["origin"] == "DETERMINISTIC":
            assert out["model"]["status"] == "NOT_CALLED", (name, out["model"])
            assert out["status"] == "NO_DATA", (name, out["status"], out["limitations"])
    # The point of the phase: real inference happened, and the log can show it.
    assert any(m["backend"] == "ollama" and m["model"] == MODEL
               for m in (v["model"] for v in body["results"].values()))


def test_one_agent_failing_does_not_stop_the_roster(env, project, stub):
    stub.script = [{"status": 500, "raw": "boom"}]
    stub.default = json_reply({"candidates": []})
    r = env[0].post(f"{API_PREFIX}/projects/{project}/agents/run-all", json={})
    assert r.status_code == 200
    assert len(r.json()["results"]) == 12
    origins = r.json()["origins"]
    assert "AI_INFERENCE" in origins and "DETERMINISTIC_FALLBACK" in origins


def test_a_refused_model_call_is_reported_as_deterministic(env, project):
    """With auto-run off, an unattended pipeline call keeps the deterministic label — never AI."""
    settings = env[1].model_copy(update={"auto_run_llm_tasks": False})
    with session_scope() as db:
        pid = db.query(models.ResearchProject).filter_by(code=project).first().id
        out = agents.run_agent("topic_discovery", db, pid, settings=settings,
                               commit=False).as_dict()
    assert out["model"]["origin"] == "DETERMINISTIC_FALLBACK"
    assert out["model"]["status"] == "BLOCKED"
    assert "LRP_AUTO_RUN_LLM_TASKS=false" in out["model"]["fallback_reason"]


def test_the_settings_route_describes_the_model_path_without_a_key(env):
    body = env[0].get(f"{API_PREFIX}/settings").json()
    block = body["text_to_llm"]
    assert block["backend"] == "ollama"
    assert block["model"] == MODEL
    assert block["base_url"].startswith("http://127.0.0.1:")
    assert block["timeout_seconds"] == 5
    assert block["max_output_tokens"] == 1400
    assert block["auto_run_llm_tasks"] is True
    assert block["allow_manuscript_text_to_external_llm"] is False
    assert body["flags"]["openai_compatible_api_key"] in ("", "***configured***")


def _script_env(stub) -> dict:
    """The environment handed to a spawned checker: the configuration under test, plus the stub.

    ``scripts/check_local_ai.py`` takes no dotenv-path argument -- it reads whatever ``.env`` the
    repository happens to have, exactly as the shipped application does. On a runner with no such
    file the script sees compiled defaults, reports ``LRP_LLM_BACKEND='none'`` and exits 2 for a
    reason that has nothing to do with what this test is about. So the configuration is passed to the
    child through the process environment instead, which is the other source every setting is
    addressed by, from the same file the in-process cases read. The assertions below then hold for
    any machine, and stay about what the checker does with a populated local-AI configuration.
    """
    from dotenv import dotenv_values

    configured = {k: v for k, v in dotenv_values(str(ENV_FILE)).items() if v is not None}
    configured.update({"LRP_OLLAMA_BASE_URL": stub_url(stub),
                       "LRP_OLLAMA_TIMEOUT_SECONDS": "5",
                       "PYTHONIOENCODING": "utf-8"})
    return {**os.environ, **configured}


def test_the_health_check_script_passes_against_the_stub(stub):
    """The deliverable runs as a real process and reports what it actually contacted."""
    env_vars = _script_env(stub)
    proc = subprocess.run([sys.executable, str(PROJECT_ROOT / "scripts" / "check_local_ai.py")],
                          cwd=str(PROJECT_ROOT), env=env_vars, capture_output=True, text=True,
                          timeout=180)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "test inference returned text" in proc.stdout
    assert "loopback only, no hosted API was called" in proc.stdout
    assert "timeout handling works" in proc.stdout or "timeout probe" in proc.stdout
    assert "no configured credential value appears" in proc.stdout
    assert MODEL in proc.stdout


def test_the_health_check_script_names_the_missing_model(stub):
    stub.tags = ["somethingelse:latest"]
    env_vars = _script_env(stub)
    proc = subprocess.run([sys.executable, str(PROJECT_ROOT / "scripts" / "check_local_ai.py")],
                          cwd=str(PROJECT_ROOT), env=env_vars, capture_output=True, text=True,
                          timeout=180)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert f"ollama pull {MODEL}" in proc.stdout


def test_the_hosted_health_check_refuses_an_endpoint_inside_the_network():
    """LRAI-SEC-001: a configured URL is unvalidated input, and the checker says so before it asks.

    ``https://169.254.169.254`` is the cloud metadata service, which a hostname-free literal reaches
    without any DNS to argue with. The script has to report the policy refusal, not a connection
    failure, and it must do it without sending a prompt.
    """
    env_vars = {**os.environ,
                "LRP_LLM_BACKEND": "openai_compatible",
                "LRP_OPENAI_COMPATIBLE_BASE_URL": "https://169.254.169.254/v1",
                "LRP_OPENAI_COMPATIBLE_API_KEY": "a-key-the-script-must-not-print",
                "LRP_OPENAI_COMPATIBLE_MODEL": "someone-elses-model",
                "LRP_OPENAI_COMPATIBLE_FREE_TIER": "true",
                "LRP_OFFLINE_MODE": "false",
                "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.run([sys.executable, str(PROJECT_ROOT / "scripts" / "check_web_ai.py")],
                          cwd=str(PROJECT_ROOT), env=env_vars, capture_output=True, text=True,
                          timeout=180)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "outside the outbound policy" in proc.stdout
    assert "private/loopback" in proc.stdout
    assert "a-key-the-script-must-not-print" not in proc.stdout


# ---------------------------------------------------- what the workbench is allowed to claim


def test_the_api_reports_a_runtime_it_just_asked(env):
    """§3/§5: "local AI ready" has to come from the runtime, not from a setting."""
    client, _settings, server = env
    r = client.get(f"{API_PREFIX}/system/model")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "reachable", body
    assert body["request_tested"] is True
    assert body["inference_possible"] is True
    assert body["configured"]["backend"] == "ollama"
    assert body["configured"]["model"] == MODEL
    assert MODEL in body["listing"]["models"]
    assert body["listing"]["configured_present"] is True
    assert body["fix"] == ""
    probed = [s for s in server.seen if s[0] == "GET" and s[1] == "/api/tags"]
    assert probed, "the route claimed a state it never asked about"


def test_a_running_runtime_without_the_model_is_not_reported_as_ready(env):
    """The two failures look identical from `.env` and are nothing alike in the fix.

    `reachable` with the configured name absent means pull the model; `unreachable` means start the
    runtime. Collapsing them is what sends a researcher to the wrong command, and calling the first
    one "ready" is what the brief forbids.
    """
    client, _settings, server = env
    server.tags = []
    body = client.get(f"{API_PREFIX}/system/model").json()
    assert body["status"] == "model_missing", body
    assert body["inference_possible"] is False, "a missing model was called a working one"
    assert body["listing"]["configured_present"] is False
    assert body["fix"] == f"ollama pull {MODEL}", body["fix"]
    assert body["configured"]["available"] is True, "the runtime itself is up, and that stays said"


def test_a_runtime_that_does_not_answer_is_reported_as_unreachable(env):
    client, settings, _server = env
    settings.ollama_base_url = dead_url()
    body = client.get(f"{API_PREFIX}/system/model").json()
    assert body["status"] == "unreachable", body
    assert body["request_tested"] is True
    assert body["inference_possible"] is False
    assert body["listing"]["reachable"] is False
    # The error text is the operating system's, so only the class of failure is portable wording.
    assert "connection" in body["listing"]["error"].lower(), body["listing"]["error"]
    assert "ollama serve" in body["fix"]


def test_offline_mode_probes_nothing_and_says_so(env):
    """`LRP_OFFLINE_MODE` must not be quietly defeated by a status page."""
    client, settings, server = env
    before = len(server.seen)
    settings.offline_mode = True
    body = client.get(f"{API_PREFIX}/system/model").json()
    assert body["status"] == "not_tested", body
    assert body["request_tested"] is False
    assert body["listing"]["reachable"] is None
    assert body["inference_possible"] is False
    assert len(server.seen) == before, "the status route sent a request while offline"
    assert "offline mode is on" in body["configured"]["reason"]
