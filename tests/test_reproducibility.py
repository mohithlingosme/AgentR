"""Can a record say which instructions produced it? These tests check that it can, and that the
answer is a fingerprint of the code rather than a number somebody remembered to bump.

Cards LRAI-PRD-006 (a claim must name the model, prompt and rules that produced it), LRAI-ENG-006
(searches and scoring are reproducible from the record) and LRAI-OPP-007 (a candidate says which
rules screened it) all fail or pass on one property: the version stamped into a row must change when
the instructions change, and must not change when they do not. A test that only checks "a version
field is non-empty" would pass on a hardcoded string, so none of the tests below accept a constant —
each one either perturbs the instructions and expects a new digest, or checks that a record written
before stamping reads `untracked` instead of inheriting today's digest.

Two limits these tests keep visible rather than tidied away:

* the digests prove which code ran, not that its output was right, and not that the configured model
  really holds the context window it was sent (the profiles are declared budgets, LRAI-CFG-004);
* a bundle cannot reproduce a model call — the prompt inputs are the project rows, the profile and
  the provider responses of that day. The export therefore says *which instructions* and never
  claims *rerun this to get the same text*.

The stub server is real HTTP on loopback, in the style of `tests/test_local_ai.py`, because the
claim being tested is about the bytes that leave the process.
"""
from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from legalresearch import __version__
from legalresearch.config import Settings
from legalresearch.db.base import session_scope
from legalresearch.llm import agents as agent_roster
from legalresearch.llm import models as task_profiles
from legalresearch.llm.gateway import LLMGateway
from legalresearch.opportunities import service as opp
from legalresearch.ops import export_project as bundle_ops
from legalresearch.ops import diagnostics
from legalresearch.orchestration.engine import StepContext
from legalresearch.services import versions

DIGEST = re.compile(r"^sha256:[0-9a-f]{16}$")
FAMILIES = ("prompt_library", "query_templates", "screening_rules", "model_profiles", "rubric",
            "gate_policy", "providers")


# ------------------------------------------------------------------ the stand-in runtime

class _Handler(BaseHTTPRequestHandler):
    server_version = "StubOllama/1.0"

    def log_message(self, fmt, *args):  # silence per-request stderr noise
        pass

    def do_POST(self):  # noqa: N802 - the http.server contract
        length = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        self.server.payloads.append(json.loads(raw))
        body = json.dumps({"response": '{"answer": "kept"}', "model": "stub-1",
                           "prompt_eval_count": 11, "eval_count": 7,
                           "done_reason": "stop"}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.payloads: list[dict] = []


@pytest.fixture
def stub():
    server = _Server()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def stub_settings(tmp_path: Path, server: _Server, **overrides) -> Settings:
    base = dict(
        data_dir=tmp_path / "data", database_path=tmp_path / "repro.db",
        upload_dir=tmp_path / "data" / "uploads", cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "out", export_dir=tmp_path / "out" / "exports",
        log_dir=tmp_path / "logs", offline_mode=False, allow_paid_apis=False,
        require_approval_for_any_paid_call=True, max_single_paid_call_inr=0.0,
        default_project_budget_inr=200.0, default_paid_api_budget_inr=0.0,
        llm_backend="ollama", ollama_base_url=f"http://127.0.0.1:{server.server_address[1]}",
        ollama_model="stub-1", ollama_timeout_seconds=5, llm_max_output_tokens=1400,
        llm_temperature=0.15, auto_run_llm_tasks=True,
        allow_manuscript_text_to_external_llm=False, api_require_key=False,
    )
    return Settings(**{**base, **overrides})


# ============================================================ the version families exist and move

def test_every_instruction_family_carries_a_content_digest():
    snap = versions.snapshot()
    assert snap["app_version"] == __version__
    for family in FAMILIES:
        entry = snap[family]
        assert isinstance(entry, dict), f"{family} must name its source, not just a value"
        assert DIGEST.match(entry["version"]), (family, entry["version"])
        assert entry["derived_from"], f"{family} must say what the digest was taken from"


def test_the_prompt_digest_moves_when_the_file_moves_and_only_then(tmp_path):
    original = versions.PROMPT_LIBRARY.read_text(encoding="utf-8")
    copy = tmp_path / "library.py"
    copy.write_text(original, encoding="utf-8")
    baseline = versions.prompt_library_version(versions.PROMPT_LIBRARY)["version"]
    assert versions.prompt_library_version(copy)["version"] == baseline, \
        "the same text must digest the same way from any path"
    copy.write_text(original + "\n# an added instruction line\n", encoding="utf-8")
    assert versions.prompt_library_version(copy)["version"] != baseline, \
        "a changed instruction file must change the digest"


def test_one_prompt_can_be_named_without_the_whole_library(tmp_path):
    digest = versions.prompt_version("evidence_auditor")
    assert DIGEST.match(digest)
    assert digest != versions.prompt_version("peer_review")
    assert digest != versions.prompt_library_version()["version"]
    assert versions.prompt_version("no_such_prompt") == versions.UNTRACKED
    assert versions.prompt_version("") == versions.UNTRACKED
    # A prompt digest follows the prompt's *content*: a comment-only edit moves the library file
    # digest, not the digest of the prompt that nobody changed. Both behaviours are pinned because
    # each is the one a reviewer would otherwise misread.
    sample = tmp_path / "library.py"
    sample.write_text('A = Prompt(name="one", template="answer in JSON")\n', encoding="utf-8")
    base_prompt = versions.prompt_version("one", sample)
    base_file = versions.prompt_library_version(sample)["version"]
    assert DIGEST.match(base_prompt)
    sample.write_text('A = Prompt(name="one",  # reviewed 2026-12-22\n'
                      '               template="answer in JSON")\n', encoding="utf-8")
    assert versions.prompt_version("one", sample) == base_prompt
    assert versions.prompt_library_version(sample)["version"] != base_file
    sample.write_text('A = Prompt(name="one", template="answer in prose")\n', encoding="utf-8")
    assert versions.prompt_version("one", sample) != base_prompt


def test_the_query_and_screening_digests_track_the_files_that_hold_them(tmp_path):
    query = tmp_path / "discovery.py"
    query.write_text("def build_queries():\n    return []\n", encoding="utf-8")
    before = versions.query_template_version((query,))["version"]
    query.write_text("def build_queries():\n    return ['changed']\n", encoding="utf-8")
    assert versions.query_template_version((query,))["version"] != before
    assert versions.query_template_version(versions.QUERY_SOURCES)["version"] != before
    screen = tmp_path / "service.py"
    screen.write_text("DEDUP = 1\n", encoding="utf-8")
    assert versions.screening_rule_version((screen,))["version"] != \
        versions.screening_rule_version()["version"]


def test_a_missing_file_is_untracked_rather_than_a_digest_of_nothing(tmp_path):
    absent = tmp_path / "nowhere.py"
    assert versions.prompt_library_version(absent)["version"] == versions.UNTRACKED
    assert versions.prompt_version("topic_discovery", absent) == versions.UNTRACKED


def test_records_written_before_stamping_read_untracked_not_todays_digest():
    assert versions.call_stamp(prompt_name="")["prompt_version"] == versions.UNTRACKED
    lines = versions.readable_lines(None)
    assert any(versions.UNTRACKED in line for line in lines), lines


def test_a_digest_is_not_a_release_number_and_the_module_says_so():
    snap = versions.snapshot()
    assert "not release tags" in snap["note"]
    doc = " ".join((versions.__doc__ or "").split())
    assert "content digest" in doc and "release number" in doc and "untracked" in doc
    # The rubric family keeps the human-readable ids alongside the digest, because those ids are
    # what a methods section quotes; the digest is only the guard that they did not drift.
    assert snap["rubric"]["declared"]["rubric"] == "roqe-rubric-1.0"
    assert DIGEST.match(snap["rubric"]["version"])


# ================================================================= profiles (LRAI-CFG-004)

def test_every_roster_agent_has_a_declared_profile():
    missing = [name for name in agent_roster.AGENT_CLASSES if name not in task_profiles.AGENT_PROFILES]
    assert not missing, f"agents with no declared context budget: {missing}"
    for name, key in task_profiles.AGENT_PROFILES.items():
        assert key in task_profiles.PROFILES, (name, key)


def test_profile_budgets_are_positive_and_bounded():
    for profile in task_profiles.PROFILES.values():
        assert profile.max_output_tokens > 0
        assert profile.context_window_tokens >= profile.max_output_tokens
        window = profile.request_window()
        assert 1024 <= window <= task_profiles.MAX_CONTEXT_TOKENS
        assert profile.notes, f"{profile.key} must say what the budget is for"
    assert task_profiles.profile_for(agent="unknown_agent").key == "general"
    assert task_profiles.profile_for(task="not_a_task").key == "general"
    assert task_profiles.profile_for(task="review").key == "review"


def test_output_requests_are_clamped_to_the_profile_not_silently_ignored():
    draft = task_profiles.PROFILES["manuscript_draft"]
    assert draft.clamp_output(None) == draft.max_output_tokens
    assert draft.clamp_output(999_999) == draft.max_output_tokens
    assert draft.clamp_output(500) == 500
    assert draft.clamp_output("nonsense") == draft.max_output_tokens


def test_the_profile_catalog_declares_itself_unverified():
    rows = task_profiles.catalog()
    assert rows and all(row["verified_on_this_machine"] is False for row in rows)
    assert "not a vendor guarantee" in (task_profiles.__doc__ or "")


# =============================================================== the gateway honours the profile

def test_a_call_sends_the_profile_window_and_reports_which_profile_it_used(tmp_path, stub):
    settings = stub_settings(tmp_path, stub)
    gw = LLMGateway(None, None, settings)
    result = gw.complete("Write the section.", agent="scholarly_writing", max_tokens=9000,
                         attended=True, allow_fallback=False)
    assert result.ok, result.error
    assert result.model_profile == "manuscript_draft"
    sent = stub.payloads[-1]["options"]
    assert sent["num_ctx"] == task_profiles.PROFILES["manuscript_draft"].request_window()
    assert sent["num_predict"] == task_profiles.PROFILES["manuscript_draft"].max_output_tokens, \
        "a request above the profile ceiling must be clamped, not passed through"


def test_an_unclassified_call_keeps_the_budget_the_gateway_used_before_profiles_existed(tmp_path,
                                                                                        stub):
    settings = stub_settings(tmp_path, stub)
    result = LLMGateway(None, None, settings).complete("Classify this.", attended=True,
                                                       allow_fallback=False)
    assert result.model_profile == "general"
    assert stub.payloads[-1]["options"]["num_ctx"] == 8192


def test_a_profile_survives_a_cache_hit_without_being_invented(tmp_path, stub):
    settings = stub_settings(tmp_path, stub)
    first = LLMGateway(None, None, settings).complete("Cached please.", agent="case_law_analyst",
                                                      attended=True, allow_fallback=False)
    second = LLMGateway(None, None, settings).complete("Cached please.", agent="case_law_analyst",
                                                        attended=True, allow_fallback=False)
    assert second.cached is True, "the second call must actually have been served from the cache"
    assert len(stub.payloads) == 1
    assert second.model_profile == first.model_profile == "legal_analysis"


def test_describe_publishes_the_profiles_as_declared_budgets_only(tmp_path, stub):
    info = LLMGateway(None, None, stub_settings(tmp_path, stub)).describe()
    assert any(row["key"] == "review" for row in info["task_profiles"])
    assert "not a verified capability" in info["profile_note"]


# ==================================================================== what a record carries

def test_a_step_payload_names_the_prompt_that_produced_it():
    ctx = StepContext.__new__(StepContext)
    ctx.step = SimpleNamespace(code="S07", agent="evidence_auditor")
    ctx.task = SimpleNamespace(id=1, code="T-1")
    result = SimpleNamespace(backend="ollama", model="stub-1", status="OK", fallback_used=False,
                             fallback_reason="", origin="AI_INFERENCE", latency_ms=12,
                             input_tokens=11, output_tokens=7, model_profile="evidence")
    annotated = StepContext.record_llm(ctx, result, "evidence_auditor")
    prov = annotated["provenance"]
    assert DIGEST.match(prov["prompt_version"])
    assert prov["prompt_version"] != versions.prompt_version("peer_review")
    assert prov["prompt_library_version"] == versions.snapshot()["prompt_library"]["version"]
    assert prov["app_version"] == __version__
    assert annotated["model_profile"] == "evidence"
    assert annotated["requires_human_review"] is True


def test_a_step_without_a_purpose_says_so_instead_of_borrowing_another_digest():
    ctx = StepContext.__new__(StepContext)
    ctx.step = SimpleNamespace(code="S01", agent="")
    ctx.task = SimpleNamespace(id=1, code="T-1")
    result = SimpleNamespace(backend="none", model="", status="BLOCKED", fallback_used=True,
                            fallback_reason="no backend", origin="DETERMINISTIC", latency_ms=0,
                            input_tokens=0, output_tokens=0, model_profile="")
    prov = StepContext.record_llm(ctx, result, "")["provenance"]
    assert prov["purpose"] == ""
    assert prov["prompt_version"] == versions.UNTRACKED


def test_a_discovery_run_stores_the_rules_it_screened_with():
    with session_scope(commit=False) as session:
        run = opp.start_discovery_run(session, intake_engine=next(iter(opp.INTAKE_ENGINES)),
                                      inputs={"note": "caller keys are kept"},
                                      profile_version_id=None, actor="Meera Krishnan")
        stamped = run.inputs
    assert stamped["note"] == "caller keys are kept"
    compact = stamped["versions"]
    assert compact == versions.compact()
    assert DIGEST.match(compact["screening_rules"])
    assert DIGEST.match(compact["query_templates"])


def test_compact_stamp_is_small_enough_for_a_row_and_reads_as_ids():
    compact = versions.compact()
    assert len(json.dumps(compact)) < 900
    assert all(not isinstance(v, dict) for v in compact.values())


def test_search_log_notes_line_is_a_readable_provenance_string():
    line = versions.notes_line({"query_code": "Q3-keywords"})
    assert line.startswith("provenance: app=")
    assert "query_templates=sha256:" in line and "providers=sha256:" in line
    assert line.endswith("query_code=Q3-keywords")


# ============================================================== what leaves the machine

def test_the_export_manifest_names_the_instructions_that_produced_the_text(tmp_path, stub):
    settings = stub_settings(tmp_path, stub)
    block = bundle_ops._reproducibility(settings)
    assert block["exporter_version"] == __version__
    assert DIGEST.match(block["instructions"]["prompt_library"]["version"])
    assert block["model_backend"] == "ollama"
    assert block["provider_keys_included"] is False
    # The honest limit, in the file a reviewer reads: digests, not regeneration.
    assert "cannot" in block["caveat"] and "regenerate" in block["caveat"]

    readme = bundle_ops._readme(SimpleNamespace(code="REPRO-1", title="T"), "REPRO-1-project-export",
                                {"included": False}, block)
    assert "## What produced the text" in readme
    assert "prompt library" in readme and "ROQE rubric" in readme
    assert block["instructions"]["prompt_library"]["version"] in readme


def test_the_diagnostics_report_carries_the_same_versions_a_run_was_stamped_with():
    section = diagnostics._versions_section({"schema": {"current_version": 16, "head_version": 16,
                                                        "up_to_date": True}})
    instructions = section["instructions"]
    assert section["app"] == instructions["app_version"] == __version__
    for family in FAMILIES:
        assert instructions[family]["version"] == versions.snapshot()[family]["version"]


def test_readable_lines_are_plain_words_for_a_reviewer():
    stamp = {**versions.compact(), "providers": "sha256:0000000000000000"}
    lines = versions.readable_lines(stamp)
    assert any(line.startswith("prompt_library: sha256:") for line in lines)
    assert any(line.startswith("providers: ") for line in lines)
    profile_lines = versions.readable_lines({"prompt_library": "sha256:1111111111111111",
                                             "model_profile": {"key": "review",
                                                               "context_window_tokens": 24576,
                                                               "max_output_tokens": 3072}})
    assert any("declared not probed" in line for line in profile_lines), profile_lines
