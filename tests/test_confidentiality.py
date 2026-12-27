"""LRAI-SEC-003: confidentiality, external-transfer consent and secret redaction.

Default-local is the rule: unpublished manuscript text and confidential source material stay on the
machine unless a named human has approved that exact destination and that exact data category, a
global switch is explicitly on, and the approval has not expired. The tests below drive the real
gateway with a stand-in ``requests.post`` so a refusal is proven by the absence of a transport call,
not by reading a flag:

* a hosted endpoint is refused for manuscript text, confidential prompts and projects holding
  restricted uploads; a PENDING record with destination, categories, purpose and terms is opened;
* manuscript and confidential-source approvals are separate gates and neither satisfies the other;
* an APPROVED record bound to the destination allows the call, and bookings stay at zero for a
  declared free tier;
* an expired approval and an approval for a different base URL are both refused;
* a restricted document keeps the project in confidential-source handling until cleared;
* the disclosure endpoint names destination, categories, purpose, truthful terms and version;
* secrets are masked in public settings, log redaction, diagnostic reports, backups and exports;
* the frontend keeps no hidden client-side cache of research content or credentials.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta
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
from legalresearch.domain.enums import ApprovalGate, ApprovalState
from legalresearch.domain.timeutils import utc_now
from legalresearch.llm.gateway import LLMGateway
from legalresearch.ops import backup as backup_ops
from legalresearch.ops import diagnostics
from legalresearch.ops import export_project as export_ops
from legalresearch.ops import logsetup
from legalresearch.services import confidentiality
from legalresearch.services import documents as document_service
from legalresearch.services import projects as project_service

HUMAN = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}

#: Values that must never appear in a public settings payload, log line, report, backup or export.
SECRET_OPENAI = "sk-confidentiality-shape-0123456789"
SECRET_ACCESS = "access-key-confidentiality-shape"
SECRET_COURTLISTENER = "courtlistener-token-shape-9876543210"


class _OpenAIReply:
    status_code = 200
    headers = {"Content-Type": "application/json"}

    def __init__(self, text: str = "READY"):
        self._payload = {
            "choices": [{"message": {"content": text}}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 1},
            "model": "free-model",
        }
        self.content = json.dumps(self._payload).encode("utf-8")

    def json(self) -> dict:
        return dict(self._payload)


def _settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        _env_file=None,
        data_dir=tmp_path / "data",
        database_path=tmp_path / "data" / "local.db",
        upload_dir=tmp_path / "data" / "uploads",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "out",
        export_dir=tmp_path / "out" / "exports",
        log_dir=tmp_path / "logs",
        backup_dir=tmp_path / "backups",
        offline_mode=False,
        allow_paid_apis=False,
        require_approval_for_any_paid_call=True,
        max_single_paid_call_inr=0.0,
        default_project_budget_inr=200.0,
        default_paid_api_budget_inr=0.0,
        llm_backend="openai_compatible",
        openai_compatible_base_url="https://api.example.test/v1",
        openai_compatible_model="free-model",
        openai_compatible_api_key=SECRET_OPENAI,
        openai_compatible_free_tier=True,
        api_access_key=SECRET_ACCESS,
        courtlistener_api_token=SECRET_COURTLISTENER,
        ollama_base_url="http://127.0.0.1:11434",
        ollama_model="qwen2.5:7b-instruct",
        ollama_timeout_seconds=5,
        llm_max_output_tokens=1400,
        llm_temperature=0.15,
        auto_run_llm_tasks=False,
        allow_manuscript_text_to_external_llm=False,
        allow_confidential_source_to_external_llm=False,
        api_require_key=False,
    )
    return Settings(**{**base, **overrides})


def _hosted(settings: Settings, **updates) -> Settings:
    return settings.model_copy(update=updates)


@pytest.fixture
def env(tmp_path):
    settings = _settings(tmp_path)
    saved = (db_base._engine, db_base._SessionFactory)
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
            r = client.post(f"{API_PREFIX}/projects", json={
                "title": "Confidentiality Controls in Legal Research",
                "research_problem": "When may a draft or source leave the researcher's machine?",
                "jurisdiction": "India",
                "code": "SEC003-1",
            })
            assert r.status_code == 201, r.text
            yield client, settings, r.json()["project"]["id"]
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def transport(monkeypatch):
    """A stand-in HTTP transport that records every outbound call."""
    calls: list[tuple[str, dict]] = []

    def post(url, **kwargs):
        calls.append((str(url), kwargs))
        return _OpenAIReply()

    monkeypatch.setattr("requests.post", post)

    def boom(*args, **kwargs):  # pragma: no cover - refusal tests assert this was never used
        raise AssertionError("a refused transfer reached the transport")

    return calls, monkeypatch, boom


def _complete(settings: Settings, project_id: int, prompt: str, **kwargs):
    with session_scope() as db:
        return LLMGateway(db, project_id, settings).complete(
            prompt, purpose="test", agent="writer", attended=True, **kwargs)


def _approvals(project_id: int, gate: ApprovalGate | None = None) -> list[models.ApprovalRecord]:
    with session_scope() as db:
        q = db.query(models.ApprovalRecord).filter_by(project_id=project_id)
        if gate is not None:
            q = q.filter_by(gate=gate)
        return list(q.order_by(models.ApprovalRecord.id).all())


def _approve_all(project_id: int, gate: ApprovalGate | None = None, *, category: str = "") -> None:
    rows = [r for r in _approvals(project_id, gate) if r.state == ApprovalState.PENDING]
    if category:
        rows = [r for r in rows if category in ((r.scope_json or {}).get("categories") or [])]
    assert rows, f"no pending approval to sign for gate={gate} category={category}"
    with session_scope() as db:
        for row in rows:
            project_service.decide_approval(
                db, row.id, approve=True, decided_by="Meera Krishnan", note="scoped consent")


def _add_document(project_id: int, name: str = "witness-statement.txt") -> int:
    with session_scope() as db:
        doc = models.Document(
            project_id=project_id, original_filename=name, stored_path=name,
            sha256="a" * 64, size_bytes=64, extension=".txt", mime_type="text/plain",
            media_class="TEXT", origin="UPLOAD",
        )
        db.add(doc)
        db.flush()
        return int(doc.id)


# ======================================================= default-local handling and consent scopes

def test_destination_is_local_for_loopback_and_external_elsewhere(tmp_path):
    local = _settings(tmp_path).model_copy(update={
        "llm_backend": "ollama", "ollama_base_url": "http://127.0.0.1:11434/"})
    d_local = confidentiality.destination(local)
    assert d_local["external"] is False
    assert d_local["base_url"] == "http://127.0.0.1:11434"
    assert confidentiality.transfer_terms(local)["known"] is True
    assert "nothing leaves this machine" in confidentiality.transfer_terms(local)["retention"]

    hosted = _hosted(_settings(tmp_path))
    d_host = confidentiality.destination(hosted)
    assert d_host["external"] is True
    assert d_host["destination_id"] == "openai_compatible:https://api.example.test/v1"
    assert "api.example.test" in d_host["destination_id"]
    terms = confidentiality.transfer_terms(hosted)
    assert terms["known"] is False
    assert "no retention term is verified" in terms["retention"]
    assert "no training or model-improvement terms are verified" in terms["training"]
    assert SECRET_OPENAI not in json.dumps(d_host)


def test_disclosure_names_destination_categories_terms_and_rule(env):
    client, settings, pid = env
    r = client.get(f"{API_PREFIX}/system/data-transfer", params={"project": "SEC003-1"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["local_by_default"] is True
    assert body["destination"]["external"] is True
    assert body["destination"]["destination_id"] == "openai_compatible:https://api.example.test/v1"
    assert body["destination"]["host"] == "api.example.test"
    assert "AI-assisted legal research" in body["purpose"]
    assert body["terms"]["known"] is False
    assert "no training or model-improvement terms are verified" in body["terms"]["training"]
    cats = {c["id"]: c for c in body["data_categories"]}
    assert set(cats) == {"manuscript", "confidential_source"}
    assert cats["manuscript"]["approval_gate"] == ApprovalGate.EXTERNAL_MODEL_UPLOAD.value
    assert cats["confidential_source"]["approval_gate"] == ApprovalGate.SHARE_CONFIDENTIAL.value
    assert cats["manuscript"]["global_switch_enabled"] is False
    assert cats["manuscript"]["default"] == "local_only_until_approved"
    assert cats["manuscript"]["approval"]["state"] == ApprovalState.PENDING.value
    assert cats["manuscript"]["approval"]["valid_for_this_destination"] is False
    assert body["restricted_document_count"] == 0
    assert "destination id" in body["approval_rule"]
    assert SECRET_OPENAI not in json.dumps(body) and SECRET_ACCESS not in json.dumps(body)


# ============================================================================ denied by default

def test_hosted_manuscript_transfer_is_refused_and_opens_a_scoped_gate(env, transport):
    _, settings, pid = env
    calls, _, _ = transport
    result = _complete(settings, pid, "[MANUSCRIPT] an unpublished paragraph",
                       includes_manuscript_text=True)
    assert result.status == "BLOCKED"
    assert "requires LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM" in result.fallback_reason
    assert calls == [], "a refused transfer reached the transport"
    rows = _approvals(pid, ApprovalGate.EXTERNAL_MODEL_UPLOAD)
    assert len(rows) == 1
    row = rows[0]
    assert row.state == ApprovalState.PENDING
    assert row.requested_by == "llm_gateway"
    assert row.scope_json["destination"] == "openai_compatible:https://api.example.test/v1"
    assert row.scope_json["categories"] == ["manuscript"]
    assert row.payload["destination"] == "openai_compatible:https://api.example.test/v1"
    assert row.payload["data_categories"] == ["manuscript"]
    assert "AI-assisted legal research" in row.payload["purpose"]
    assert "no retention term is verified" in row.payload["retention_terms"]
    assert "no training or model-improvement terms are verified" in row.payload["training_terms"]
    assert "[MANUSCRIPT]" not in row.detail, "approval detail must not carry the prompt body"
    with session_scope() as db:
        audits = db.query(models.AuditLog).filter_by(
            project_id=pid, action="llm.upload_blocked").all()
        assert audits and audits[0].after["categories"] == ["manuscript"]
        assert db.query(models.LlmCall).filter_by(status="OK").count() == 0


def test_confidential_prompt_needs_its_own_switch_and_share_confidential_gate(env, transport):
    _, settings, pid = env
    calls, _, _ = transport
    result = _complete(settings, pid, "[CONFIDENTIAL] client interview notes",
                       includes_confidential=True)
    assert result.status == "BLOCKED"
    assert "LRP_ALLOW_CONFIDENTIAL_SOURCE_TO_EXTERNAL_LLM" in result.fallback_reason
    assert "SHARE_CONFIDENTIAL" in result.fallback_reason
    assert calls == []
    rows = _approvals(pid, ApprovalGate.SHARE_CONFIDENTIAL)
    assert len(rows) == 1 and rows[0].scope_json["categories"] == ["confidential_source"]
    assert _approvals(pid, ApprovalGate.EXTERNAL_MODEL_UPLOAD) == []


def test_configuring_a_key_does_not_by_itself_authorise_manuscript_transfer(env, transport):
    """The API key is a credential, not consent: the upload stays blocked until a human decides."""
    _, settings, pid = env
    calls, monkeypatch, boom = transport
    monkeypatch.setattr("requests.post", boom)
    result = _complete(settings, pid, "[MANUSCRIPT] chapter one", includes_manuscript_text=True)
    assert result.status == "BLOCKED"
    assert calls == []
    assert settings.openai_compatible_api_key
    assert settings.allow_manuscript_text_to_external_llm is False


def test_manuscript_and_confidential_approvals_are_separate_gates(env, transport):
    client, settings, pid = env
    calls, monkeypatch, boom = transport
    on = _hosted(settings, allow_manuscript_text_to_external_llm=True,
                 allow_confidential_source_to_external_llm=True)
    first = _complete(on, pid, "[MANUSCRIPT] section two", includes_manuscript_text=True)
    assert first.status == "BLOCKED"
    _approve_all(pid, ApprovalGate.EXTERNAL_MODEL_UPLOAD, category="manuscript")
    # Manuscript is now approved; a confidential-source prompt is still refused and opens its own gate.
    monkeypatch.setattr("requests.post", boom)
    second = _complete(on, pid, "[CONFIDENTIAL] sealed annex", includes_confidential=True)
    assert second.status == "BLOCKED"
    assert calls == []
    assert "missing scope-specific approval" in second.fallback_reason
    share = _approvals(pid, ApprovalGate.SHARE_CONFIDENTIAL)
    assert len(share) == 1 and share[0].state == ApprovalState.PENDING
    # The manuscript approval never satisfies the confidential gate, and vice versa.
    rows = _approvals(pid, ApprovalGate.EXTERNAL_MODEL_UPLOAD)
    assert rows[0].scope_json["categories"] == ["manuscript"]
    assert _approvals(pid, ApprovalGate.SHARE_CONFIDENTIAL)[0].scope_json["categories"] == [
        "confidential_source"]


def test_global_switch_alone_without_approval_still_refuses(env, transport):
    _, settings, pid = env
    calls, _, _ = transport
    on = _hosted(settings, allow_manuscript_text_to_external_llm=True)
    result = _complete(on, pid, "[MANUSCRIPT] unsanctioned send", includes_manuscript_text=True)
    assert result.status == "BLOCKED"
    assert "missing scope-specific approval" in result.fallback_reason
    assert calls == []
    assert len(_approvals(pid, ApprovalGate.EXTERNAL_MODEL_UPLOAD)) == 1


# ============================================================================ approved transfer

def test_approved_destination_scoped_manuscript_transfer_is_allowed(env, transport):
    _, settings, pid = env
    calls, _, _ = transport
    on = _hosted(settings, allow_manuscript_text_to_external_llm=True)
    prompt = "[MANUSCRIPT] an approved draft paragraph"
    refused = _complete(on, pid, prompt, includes_manuscript_text=True)
    assert refused.status == "BLOCKED"
    _approve_all(pid, ApprovalGate.EXTERNAL_MODEL_UPLOAD, category="manuscript")
    ok = _complete(on, pid, prompt, includes_manuscript_text=True)
    assert ok.status == "OK" and ok.text == "READY"
    assert ok.external is True
    assert len(calls) == 1
    assert calls[0][0] == "https://api.example.test/v1/chat/completions"
    with session_scope() as db:
        row = db.query(models.LlmCall).filter_by(status="OK").order_by(
            models.LlmCall.id.desc()).first()
        assert float(row.cost_inr or 0.0) == 0.0
        stored = " ".join([row.prompt_code or "", row.prompt_fingerprint or "",
                           row.fallback_reason or "", row.error or ""])
        assert "unpublished paragraph" not in stored, "prompt body must not be logged"
        assert len(row.prompt_fingerprint or "") == 32
        assert row.prompt_chars == len(prompt)
        audit = db.query(models.AuditLog).filter_by(
            project_id=pid, action="approval.approved").order_by(
            models.AuditLog.id.desc()).first()
        assert audit is not None and audit.actor == "Meera Krishnan"
    with session_scope() as db:
        shown = confidentiality.disclosure(db, on, pid)
    manuscript = next(c for c in shown["data_categories"] if c["id"] == "manuscript")
    assert manuscript["approval"]["state"] == "APPROVED"
    assert manuscript["approval"]["valid_for_this_destination"] is True
    assert manuscript["approval"]["approval_version"].startswith("APR-")
    assert manuscript["approval"]["decided_by"] == "Meera Krishnan"
    assert manuscript["approval"]["scope"]["destination"] == (
        "openai_compatible:https://api.example.test/v1")
    confidential = next(c for c in shown["data_categories"] if c["id"] == "confidential_source")
    assert confidential["approval"]["state"] == "PENDING"


def test_approved_confidential_source_transfer_is_allowed(env, transport):
    _, settings, pid = env
    calls, _, _ = transport
    on = _hosted(settings, allow_confidential_source_to_external_llm=True)
    prompt = "[CONFIDENTIAL] interview transcript"
    assert _complete(on, pid, prompt, includes_confidential=True).status == "BLOCKED"
    assert calls == []
    _approve_all(pid, ApprovalGate.SHARE_CONFIDENTIAL, category="confidential_source")
    ok = _complete(on, pid, prompt, includes_confidential=True)
    assert ok.status == "OK" and ok.text == "READY"
    assert len(calls) == 1


# ============================================================ expired and destination-changed gates

def test_expired_approval_is_refused_and_reopens_the_gate(env, transport):
    _, settings, pid = env
    calls, _, _ = transport
    on = _hosted(settings, allow_manuscript_text_to_external_llm=True)
    prompt = "[MANUSCRIPT] expired consent paragraph"
    assert _complete(on, pid, prompt, includes_manuscript_text=True).status == "BLOCKED"
    _approve_all(pid, ApprovalGate.EXTERNAL_MODEL_UPLOAD, category="manuscript")
    with session_scope() as db:
        row = db.query(models.ApprovalRecord).filter_by(
            gate=ApprovalGate.EXTERNAL_MODEL_UPLOAD).one()
        assert row.state == ApprovalState.APPROVED
        row.expires_at = utc_now() - timedelta(hours=1)
        row.updated_at = utc_now()
    refused = _complete(on, pid, prompt, includes_manuscript_text=True)
    assert refused.status == "BLOCKED"
    assert "missing scope-specific approval for: manuscript" in refused.fallback_reason
    assert calls == []
    pending = [r for r in _approvals(pid, ApprovalGate.EXTERNAL_MODEL_UPLOAD)
               if r.state == ApprovalState.PENDING]
    assert len(pending) == 1
    with session_scope() as db:
        shown = confidentiality.disclosure(db, on, pid)
    manuscript = next(c for c in shown["data_categories"] if c["id"] == "manuscript")
    assert manuscript["approval"]["state"] in {"EXPIRED", "PENDING"}
    assert manuscript["approval"]["valid_for_this_destination"] is False


def test_changing_the_base_url_invalidates_the_approval(env, transport):
    _, settings, pid = env
    calls, _, _ = transport
    on = _hosted(settings, allow_manuscript_text_to_external_llm=True)
    prompt = "[MANUSCRIPT] destination-bound paragraph"
    assert _complete(on, pid, prompt, includes_manuscript_text=True).status == "BLOCKED"
    _approve_all(pid, ApprovalGate.EXTERNAL_MODEL_UPLOAD, category="manuscript")
    assert _complete(on, pid, prompt, includes_manuscript_text=True).status == "OK"
    assert len(calls) == 1
    moved = _hosted(on, openai_compatible_base_url="https://other.example.test/v1")
    moved_prompt = "[MANUSCRIPT] destination-bound paragraph two"
    refused = _complete(moved, pid, moved_prompt, includes_manuscript_text=True)
    assert refused.status == "BLOCKED"
    assert "destination openai_compatible:https://other.example.test/v1" in refused.fallback_reason
    assert len(calls) == 1, "the old approval was replayed to a new destination"
    scopes = [r.scope_json for r in _approvals(pid, ApprovalGate.EXTERNAL_MODEL_UPLOAD)]
    assert {s["destination"] for s in scopes} == {
        "openai_compatible:https://api.example.test/v1",
        "openai_compatible:https://other.example.test/v1",
    }


def test_cache_is_keyed_by_destination_so_a_new_endpoint_is_not_replayed(env, transport):
    _, settings, pid = env
    calls, _, _ = transport
    on = _hosted(settings, allow_manuscript_text_to_external_llm=True)
    prompt = "[MANUSCRIPT] cached paragraph"
    assert _complete(on, pid, prompt, includes_manuscript_text=True).status == "BLOCKED"
    _approve_all(pid, ApprovalGate.EXTERNAL_MODEL_UPLOAD, category="manuscript")
    assert _complete(on, pid, prompt, includes_manuscript_text=True).status == "OK"
    assert len(calls) == 1
    # Same prompt and same destination: served from cache, no second transport call.
    assert _complete(on, pid, prompt, includes_manuscript_text=True).status == "OK"
    assert len(calls) == 1
    moved = _hosted(on, openai_compatible_base_url="https://other.example.test/v1")
    refused = _complete(moved, pid, prompt, includes_manuscript_text=True)
    assert refused.status == "BLOCKED"
    assert len(calls) == 1, "another endpoint's cached output was served under a new destination"


# ================================================================ restricted uploaded documents

def test_a_restricted_project_document_forces_confidential_source_handling(env, transport):
    _, settings, pid = env
    calls, _, _ = transport
    doc_id = _add_document(pid)
    on = _hosted(settings, allow_manuscript_text_to_external_llm=True,
                 allow_confidential_source_to_external_llm=True)
    result = _complete(on, pid, "Summarise the uploaded statement")
    assert result.status == "BLOCKED"
    assert "confidential_source" in result.fallback_reason
    assert calls == []
    with session_scope() as db:
        doc = db.get(models.Document, doc_id)
        assert doc.is_confidential is True and doc.external_upload_allowed is False
        shown = confidentiality.disclosure(db, on, pid)
    assert shown["restricted_document_count"] == 1

    # Clearing the document is the sanctioned, audited step; a human approval is still required.
    with session_scope() as db:
        cleared = document_service.clear_for_external_upload(
            db, doc_id, allowed=True, actor="Meera Krishnan", reason="publishable exhibit")
        assert cleared is not None and cleared.external_upload_allowed is True
        log = (cleared.meta or {}).get("confidentiality_log") or []
        assert log and log[-1]["actor"] == "Meera Krishnan"
    after_clear = _complete(on, pid, "Summarise the uploaded statement")
    assert after_clear.status == "OK", "a cleared document no longer forces confidential handling"
    assert len(calls) == 1
    marked = _complete(on, pid, "[CONFIDENTIAL] sealed annex", includes_confidential=True)
    assert marked.status == "BLOCKED"
    assert "missing scope-specific approval for: confidential_source" in marked.fallback_reason
    assert len(calls) == 1
    _approve_all(pid, ApprovalGate.SHARE_CONFIDENTIAL, category="confidential_source")
    ok = _complete(on, pid, "[CONFIDENTIAL] sealed annex", includes_confidential=True)
    assert ok.status == "OK" and len(calls) == 2


# ==================================================================== secrets and redaction

def test_public_settings_masks_every_credential_shape_and_keeps_flags(tmp_path):
    settings = _settings(tmp_path, api_require_key=True, openalex_api_key="openalex-shape",
                         doaj_api_key="doaj-shape", semantic_scholar_api_key="s2-shape",
                         consensus_api_key="consensus-shape", zotero_api_key="zotero-shape")
    public = settings.public_dict()
    for key in ("openai_compatible_api_key", "api_access_key", "courtlistener_api_token",
                "openalex_api_key", "doaj_api_key", "semantic_scholar_api_key",
                "consensus_api_key", "zotero_api_key"):
        assert public[key] == "***configured***", key
    assert public["api_require_key"] is True
    assert SECRET_OPENAI not in json.dumps(public)
    assert SECRET_ACCESS not in json.dumps(public)
    assert SECRET_COURTLISTENER not in json.dumps(public)
    blank = _settings(tmp_path, openai_compatible_api_key="", api_access_key="").public_dict()
    assert blank["openai_compatible_api_key"] == ""
    assert blank["api_access_key"] == ""


def test_settings_endpoint_never_echoes_the_configured_secret(env):
    client, _, _ = env
    r = client.get(f"{API_PREFIX}/settings")
    assert r.status_code == 200
    text = r.text
    assert SECRET_OPENAI not in text
    assert SECRET_ACCESS not in text
    assert SECRET_COURTLISTENER not in text
    flags = r.json()["flags"]
    assert flags["openai_compatible_api_key"] == "***configured***"
    assert r.json()["security"]["api_access_key"] == "***configured***"
    assert r.json()["text_to_llm"]["allow_confidential_source_to_external_llm"] is False


def test_log_redaction_masks_labeled_and_literal_secrets(tmp_path):
    settings = _settings(tmp_path)
    literals = logsetup._literal_secrets(settings)
    assert SECRET_OPENAI in literals and SECRET_ACCESS in literals
    raw = (f"api_key={SECRET_OPENAI} | Authorization: Bearer abcdef123456789 | "
           f"literal {SECRET_COURTLISTENER} | sk-abcdefghijklmnopqrstuvwxyz")
    masked = logsetup.redact_text(raw, literals)
    assert SECRET_OPENAI not in masked
    assert SECRET_ACCESS not in masked
    assert SECRET_COURTLISTENER not in masked
    assert "abcdef123456789" not in masked
    assert "sk-abcdefghijklmnopqrstuvwxyz" not in masked
    assert "***redacted***" in masked


def test_diagnostics_report_contains_no_secret_values(env):
    _, settings, pid = env
    with session_scope() as db:
        out = diagnostics.export_report(db, settings)
    path = Path(out["path"])
    text = path.read_text(encoding="utf-8")
    for secret in (SECRET_OPENAI, SECRET_ACCESS, SECRET_COURTLISTENER):
        assert secret not in text
    body = json.loads(text)
    assert "excludes" in body["report"]
    assert "credentials" in " ".join(body["report"]["excludes"])
    assert "redaction" in body["report"]


def test_backup_config_and_project_export_carry_no_secrets(env, tmp_path):
    _, settings, pid = env
    result = backup_ops.create_backup(settings, label="redaction", include_uploads=False)
    assert result["status"] == "created"
    backup_dir = Path(result["backup"]["path"])
    config_copy = backup_dir / "config.redacted.json"
    assert config_copy.exists()
    config_text = config_copy.read_text(encoding="utf-8")
    for secret in (SECRET_OPENAI, SECRET_ACCESS, SECRET_COURTLISTENER):
        assert secret not in config_text
    assert "***configured***" in config_text

    with session_scope() as db:
        project = db.get(models.ResearchProject, pid)
        exported = export_ops.export_project(db, project, settings=settings)
    assert exported["status"] == "exported"
    bundle = Path(exported["path"])
    for path in bundle.rglob("*"):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for secret in (SECRET_OPENAI, SECRET_ACCESS, SECRET_COURTLISTENER):
            assert secret not in text, path.name
        assert ".env" not in path.name


# ============================================================== client-side storage hygiene

def test_frontend_keeps_only_the_actor_and_no_hidden_research_cache():
    """Static scan of the browser client: no sessionStorage, IndexedDB, cookies or Cache API.

    The actor label may live in localStorage; the API key is held in module memory only and the
    research content is not written to any browser-side store by this client.
    """
    src = PROJECT_ROOT / "frontend" / "src"
    assert src.exists(), "frontend sources are expected in the repository"
    offenders: list[str] = []
    for path in src.rglob("*"):
        if path.suffix not in {".ts", ".tsx", ".js", ".jsx"}:
            continue
        if "test" in path.parts or path.name.endswith((".test.ts", ".test.tsx", ".spec.ts")):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for needle in ("sessionStorage", "indexedDB", "document.cookie", "caches.open",
                       "localStorage.clear"):
            if needle in text:
                offenders.append(f"{path.relative_to(PROJECT_ROOT)}: {needle}")
    assert offenders == [], offenders

    local_stores: dict[str, set[str]] = {}
    for path in src.rglob("*.ts*"):
        if "test" in path.parts or path.name.endswith((".test.ts", ".test.tsx", ".spec.ts")):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for key in re.findall(r"localStorage\.(?:getItem|setItem|removeItem)\(\s*['\"]([^'\"]+)",
                              text):
            local_stores.setdefault(key, set()).add(str(path.relative_to(PROJECT_ROOT)))
    assert set(local_stores) <= {"legalresearch.actor"}, local_stores

    client_ts = (src / "api" / "client.ts").read_text(encoding="utf-8")
    assert "sessionApiKey" in client_ts
    args = set(re.findall(r"localStorage\.(?:getItem|setItem|removeItem)\(\s*([^,)]+)", client_ts))
    assert args <= {"ACTOR_STORAGE_KEY"}, args
