"""SARRE lifecycle enforcement and invalidation (`LRAI-TST-007` tasks 04 and 05).

The policy engine is only a promise if the services that consume source text actually call it.
These tests link a real uploaded/extracted PDF to a source-access case through the case
identifier and then exercise each of the six rights dimensions independently across extraction,
search/indexing, retrieval, LLM transfer, retention and export, plus invalidation after a
restriction change that arrives after indexing and after a manuscript/package were approved.
"""
from __future__ import annotations

import textwrap

import pymupdf
import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import select

from legalresearch.api import deps
from legalresearch.api.app import API_PREFIX, create_app
from legalresearch.config import Settings
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import ApprovalState
from legalresearch.llm.gateway import LLMGateway
from legalresearch.manuscript import publication
from legalresearch.ops import backup as backup_ops
from legalresearch.services import documents as document_service
from legalresearch.source_access import lifecycle, sarrie

pytestmark = pytest.mark.usefixtures("_fresh_engine")
P = API_PREFIX
RIGHT_DIMS = sarrie.RIGHTS_DIMENSIONS
ALL_ALLOWED = {dim: "ALLOWED" for dim in RIGHT_DIMS}
PASSAGE = "RESTRICTED_PASSAGE_ALPHA_977 the tribunal held that the automated notice was void."


@pytest.fixture
def _fresh_engine():
    yield


@pytest.fixture
def client(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'rights.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data", database_path=tmp_path / "rights.db",
        upload_dir=tmp_path / "data" / "uploads", cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "out", export_dir=tmp_path / "data" / "exports",
        log_dir=tmp_path / "data" / "logs", offline_mode=True, allow_paid_apis=False,
        default_project_budget_inr=200.0, default_paid_api_budget_inr=0.0,
        max_single_paid_call_inr=0.0, enable_ssrn=False, enable_courtlistener=False,
        llm_backend="none",
    )
    settings.ensure_dirs()
    app = create_app(settings=settings)

    def _session(request: Request):
        with session_scope() as db:
            request.state.db_session = db
            yield db

    app.dependency_overrides[deps.db_session] = _session
    try:
        with TestClient(app) as c:
            c.headers.update({"X-Actor": "Meera Krishnan"})
            yield c
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


def _pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    y = 62.0
    for line in textwrap.wrap(text, width=78):
        page.insert_text((54, y), line, fontsize=11)
        y += 20
    data = doc.tobytes()
    doc.close()
    return data


def _project(client: TestClient, code: str = "RIGHTS-1") -> tuple[str, int]:
    r = client.post(f"{P}/projects", json={
        "title": "SARRE lifecycle project", "code": code,
        "research_problem": "Does a rights restriction stop every derived use?",
        "jurisdiction": "India"})
    assert r.status_code == 201, r.text
    project = r.json()["project"]
    with session_scope() as db:
        row = db.scalar(select(models.ResearchProject).where(
            models.ResearchProject.code == project["code"]))
        return project["code"], int(row.id)


def _case(client: TestClient, code: str, identifier: str, rights: dict[str, str]) -> dict:
    r = client.post(f"{P}/source-access/cases", params={"project": code}, json={
        "actor": "Meera Krishnan", "title": "Restricted article access case",
        "identifier": identifier, "importance": "HIGH",
        "rights": rights,
        "rights_basis": {dim: "test evidence" for dim in RIGHT_DIMS},
    })
    assert r.status_code == 200, r.text
    return r.json()


def _rights(client: TestClient, case_id: int, rights: dict[str, str], *, version_kind: str = "VERSION_OF_RECORD"):
    r = client.post(f"{P}/source-access/cases/{case_id}/rights", json={
        "actor": "Meera Krishnan", "version_kind": version_kind,
        "rights": rights, "rights_basis": {dim: "test evidence" for dim in RIGHT_DIMS}})
    assert r.status_code == 200, r.text
    return r.json()


def _upload(client: TestClient, code: str, filename: str = "restricted-article.pdf") -> dict:
    r = client.post(
        f"{P}/library/uploads",
        data={"project": code, "actor": "Meera Krishnan", "extract": "true"},
        files={"file": (filename, _pdf_bytes(PASSAGE), "application/pdf")},
    )
    assert r.status_code == 200, r.text
    return r.json()["document"]


def _sentence(db, document_id: int) -> str:
    chunks = document_service.get_chunks(db, document_id)
    assert chunks, "document did not extract"
    return chunks[0].text.strip()


# --------------------------------------------------------------- TASK-04: six dimensions


def test_rights_profile_names_who_asserted_it_and_whether_they_were_human(client):
    """LRAI-SARRE-001: a rights record is an assertion, so it has to say who made it.

    The columns existed and stayed empty. What matters is not that a name is stored but that the
    kind is the platform's decision: a machine-shaped actor is recorded as ``AGENT`` even though the
    caller chose the name, so an automation cannot file a rights profile and read as a person.
    """
    code, _ = _project(client)
    case_id = int(_case(client, code, "provenance-article.pdf", ALL_ALLOWED)["id"])

    human = client.post(f"{P}/source-access/cases/{case_id}/rights", json={
        "actor": "Meera Krishnan", "version_kind": "VERSION_OF_RECORD",
        "rights": {**ALL_ALLOWED, "tdm": "NOT_ALLOWED"},
        "rights_basis": {dim: "publisher licence email, 2026-04" for dim in RIGHT_DIMS}})
    assert human.status_code == 200, human.text
    profile = human.json()["rights_profile"]
    assert profile["verified_by"] == "Meera Krishnan"
    assert profile["verified_by_kind"] == "USER"
    assert profile["verified_at"], "an assertion records the moment it was made"

    machine = client.post(f"{P}/source-access/cases/{case_id}/rights", json={
        "actor": "agent-7", "version_kind": "PREPRINT", "rights": ALL_ALLOWED,
        "rights_basis": {dim: "automated licence sniffing" for dim in RIGHT_DIMS}})
    assert machine.status_code == 200, machine.text
    auto = machine.json()["rights_profile"]
    assert auto["verified_by"] == "agent-7"
    assert auto["verified_by_kind"] == "AGENT", "a machine-shaped actor never becomes a human record"

    with session_scope() as db:
        rows = db.scalars(select(models.SourceRightsProfile).where(
            models.SourceRightsProfile.source_access_case_id == case_id)).all()
        by_kind = {r.version_kind: r.verified_by_kind for r in rows}
        assert by_kind == {"METADATA": "USER", "VERSION_OF_RECORD": "USER", "PREPRINT": "AGENT"}

    opened = client.post(f"{P}/source-access/cases", params={"project": code}, json={
        "actor": "Meera Krishnan", "title": "Nothing asserted yet", "identifier": "unknown-scan.pdf"})
    assert opened.status_code == 200, opened.text
    default = opened.json()["rights_profiles"][0]
    assert all(state == "UNKNOWN" for state in default["rights"].values())
    assert default["verified_by"] == "" and default["verified_by_kind"] == "", (
        "an all-UNKNOWN default is the system's row, not a person's assertion")

# --------------------------------------------------------------- TASK-04: six dimensions


def test_all_six_sarre_dimensions_are_enforced_independently_across_lifecycle(client):
    code, pid = _project(client)
    case = _case(client, code, "restricted-article.pdf", ALL_ALLOWED)
    case_id = int(case["id"])
    document = _upload(client, code)
    doc_id = int(document["id"])
    assert document["extraction_status"] == "EXTRACTED", document

    # Baseline: every dimension allowed means every lifecycle path works.
    r = client.get(f"{P}/projects/{code}/document-search", params={"q": "RESTRICTED_PASSAGE_ALPHA_977"})
    assert r.status_code == 200 and r.json()["count"] == 1, r.text
    with session_scope() as db:
        assert PASSAGE.split()[0] in document_service.get_text(db, doc_id)
        assert PASSAGE.split()[0] in document_service.export_document_text(db, doc_id)
    assert client.post(f"{P}/source-access/cases/{case_id}/enforce",
                       json={"action": "read_metadata"}).status_code == 200

    # 1. read: metadata/abstract action is denied only when read is not ALLOWED.
    _rights(client, case_id, {**ALL_ALLOWED, "read": "NOT_ALLOWED"})
    r = client.post(f"{P}/source-access/cases/{case_id}/enforce",
                    json={"action": "read_metadata"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "rights_refused", r.text
    assert r.json()["error"]["dimension"] == "read"
    _rights(client, case_id, ALL_ALLOWED)

    # 2. retrieve: blocks text retrieval, but leaves TDM/search and export independent.
    _rights(client, case_id, {**ALL_ALLOWED, "retrieve": "NOT_ALLOWED"})
    with session_scope() as db:
        with pytest.raises(sarrie.RightsRefused) as caught:
            document_service.get_text(db, doc_id)
        assert caught.value.dimension == "retrieve"
        assert PASSAGE.split()[0] in document_service.get_text(db, doc_id, enforce_rights=False)
    r = client.get(f"{P}/projects/{code}/document-search", params={"q": "RESTRICTED_PASSAGE_ALPHA_977"})
    assert r.status_code == 200 and r.json()["count"] == 1, "TDM must stay independent of retrieve"
    with session_scope() as db:
        assert PASSAGE.split()[0] in document_service.export_document_text(db, doc_id)
    _rights(client, case_id, ALL_ALLOWED)

    # 3. process: blocks extraction and LLM transfer, leaves search and retrieval untouched.
    _rights(client, case_id, {**ALL_ALLOWED, "process": "NOT_ALLOWED"})
    with session_scope() as db:
        with pytest.raises(sarrie.RightsRefused) as caught:
            document_service.reextract(db, doc_id)
        assert caught.value.dimension == "process"
    with session_scope() as db:
        result = LLMGateway(db, pid, client.app.state.settings).complete(
            "summarise this passage", purpose="rights-test", agent="research_director",
            attended=True)
        reason = str(result.fallback_reason or result.error or "")
        assert result.status == "BLOCKED" and "does not permit LLM processing" in reason, (
            result.status, reason)
        assert PASSAGE.split()[0] in document_service.get_text(db, doc_id)
    r = client.get(f"{P}/projects/{code}/document-search", params={"q": "RESTRICTED_PASSAGE_ALPHA_977"})
    assert r.json()["count"] == 1, "TDM remains independent of process"
    _rights(client, case_id, ALL_ALLOWED)

    # 4. tdm: removes indexed hits and embedding/index eligibility, leaves retrieval/export.
    _rights(client, case_id, {**ALL_ALLOWED, "tdm": "NOT_ALLOWED"})
    r = client.get(f"{P}/projects/{code}/document-search", params={"q": "RESTRICTED_PASSAGE_ALPHA_977"})
    assert r.status_code == 200 and r.json()["count"] == 0, r.text
    with session_scope() as db:
        doc = db.get(models.Document, doc_id)
        with pytest.raises(sarrie.RightsRefused) as caught:
            lifecycle.assert_document_action(db, doc, "embed_index")
        assert caught.value.dimension == "tdm" and caught.value.action == "embed_index"
        assert PASSAGE.split()[0] in document_service.get_text(db, doc_id)
    _rights(client, case_id, ALL_ALLOWED)

    # 5. retain: blocks retention/backup actions; retrieval and search still work.
    _rights(client, case_id, {**ALL_ALLOWED, "retain": "NOT_ALLOWED"})
    with session_scope() as db:
        doc = db.get(models.Document, doc_id)
        with pytest.raises(sarrie.RightsRefused) as caught:
            lifecycle.assert_document_action(db, doc, "retain_copy")
        assert caught.value.dimension == "retain"
    settings = client.app.state.settings
    assert "retain=NOT_ALLOWED" in lifecycle.backup_copy_refusal(settings.database_path)
    with pytest.raises(backup_ops.BackupError):
        backup_ops.create_backup(settings, label="rights-blocked")
    r = client.get(f"{P}/projects/{code}/document-search", params={"q": "RESTRICTED_PASSAGE_ALPHA_977"})
    assert r.json()["count"] == 1, "search remains independent of retain"
    with session_scope() as db:
        assert PASSAGE.split()[0] in document_service.get_text(db, doc_id)
    _rights(client, case_id, ALL_ALLOWED)

    # 6. export: blocks document export and rights-bearing package artifacts, not retrieval.
    _rights(client, case_id, {**ALL_ALLOWED, "export": "NOT_ALLOWED"})
    with session_scope() as db:
        with pytest.raises(sarrie.RightsRefused) as caught:
            document_service.export_document_text(db, doc_id)
        assert caught.value.dimension == "export"
        assert PASSAGE.split()[0] in document_service.get_text(db, doc_id)
    with session_scope() as db:
        package = publication.assemble_package(db, pid, {
            "contents": {"abstract": PASSAGE, "neutral_master_docx": PASSAGE,
                         "cover_letter": "safe", "title_page_anonymised": "safe",
                         "keywords": "rights", "author_contributions": "safe",
                         "conflicts_of_interest": "none", "funding_statement": "none",
                         "data_availability": "none", "figures_and_tables": "none",
                         "footnote_map": {"notes": []}},
            "readiness_state": "SUBMISSION_READY_RECOMMENDED",
        }, actor="Meera Krishnan")
        refused = {m["key"] for m in package.manifest if m["status"] == "REFUSED_RIGHTS"}
        assert {"abstract", "neutral_master_docx"} <= refused, refused
        assert package.status == "ASSEMBLY_INCOMPLETE"
        assert "abstract" not in (package.contents or {})
    r = client.get(f"{P}/projects/{code}/document-search", params={"q": "RESTRICTED_PASSAGE_ALPHA_977"})
    assert r.json()["count"] == 1, "TDM/search remains independent of export"

    # Restoring ALL_ALLOWED re-enables each operation.
    _rights(client, case_id, ALL_ALLOWED)
    r = client.get(f"{P}/projects/{code}/document-search", params={"q": "RESTRICTED_PASSAGE_ALPHA_977"})
    assert r.json()["count"] == 1
    with session_scope() as db:
        assert PASSAGE.split()[0] in document_service.export_document_text(db, doc_id)


def test_unknown_rights_fail_closed_before_extraction_and_in_llm(client):
    code, pid = _project(client, code="RIGHTS-UNKNOWN")
    case = _case(client, code, "restricted-article.pdf", {
        **{dim: "UNKNOWN" for dim in RIGHT_DIMS}, "read": "ALLOWED"})
    case_id = int(case["id"])
    document = _upload(client, code)
    assert document["extraction_status"] == "BLOCKED_RIGHTS", document
    assert "extract_text" in document["extraction_error"] or "process" in document["extraction_error"]
    with session_scope() as db:
        doc = db.get(models.Document, int(document["id"]))
        assert not db.scalars(select(models.DocumentChunk).where(
            models.DocumentChunk.document_id == doc.id)).all()
        assert doc.meta.get("rights_blocked", {}).get("dimension") == "process"
        result = LLMGateway(db, pid, client.app.state.settings).complete(
            "anything", purpose="rights-test", agent="research_director", attended=True)
        assert result.status == "BLOCKED" and "source access case" in str(result.fallback_reason)

    # A restricted source status narrows even an ALLOWED profile to metadata/abstract reading.
    _rights(client, case_id, ALL_ALLOWED)
    with session_scope() as db:
        row = db.get(models.SourceAccessCase, case_id)
        row.status = "RESTRICTED_ACCESS"
        db.flush()
        doc = db.get(models.Document, int(document["id"]))
        result = lifecycle.evaluate_case(db, row, "retrieve_fulltext")
        assert result["allowed"] is False and result["state"] == "NOT_ALLOWED"
        assert lifecycle.evaluate_case(db, row, "read_metadata")["allowed"] is True
        assert lifecycle.denial_for_document(db, doc, "retrieve_fulltext")["state"] == "NOT_ALLOWED"


# --------------------------------------------- TASK-05: restriction changes and invalidation


def test_restriction_change_after_indexing_and_manuscript_drafting_invalidates(client):
    code, pid = _project(client, code="RIGHTS-CHANGE")
    case = _case(client, code, "restricted-article.pdf", ALL_ALLOWED)
    case_id = int(case["id"])
    document = _upload(client, code)
    doc_id = int(document["id"])
    with session_scope() as db:
        sentence = _sentence(db, doc_id)
        ms = models.ManuscriptVersion(
            project_id=pid, version=1, label="v1", kind="LAW_REVIEW_ARTICLE",
            title="Draft relying on restricted passage",
            abstract=sentence,
            keywords=["rights"],
            body_markdown=("## Argument\n\n" + sentence + "\n"),
            word_count=len(sentence.split()),
            status="DRAFT", approval_state=ApprovalState.PENDING, generated_by="test",
        )
        db.add(ms)
        db.flush()
        ms_id = int(ms.id)
    # Drafting/indexing existed while all rights were ALLOWED.
    r = client.get(f"{P}/projects/{code}/document-search", params={"q": "RESTRICTED_PASSAGE_ALPHA_977"})
    assert r.status_code == 200 and r.json()["count"] == 1, r.text
    assert client.get(f"{P}/projects/{code}/manuscript/export",
                      params={"format": "markdown"}).status_code == 200

    contents = {
        "neutral_master_docx": sentence, "cover_letter": "safe cover",
        "title_page_anonymised": "safe title page", "abstract": sentence,
        "keywords": "rights", "author_contributions": "safe",
        "conflicts_of_interest": "none", "funding_statement": "none",
        "data_availability": "none", "figures_and_tables": "none",
        "footnote_map": {"notes": []},
    }
    r = client.post(f"{P}/manuscript/projects/{code}/packages", json={
        "actor": "Meera Krishnan", "manuscript_version_id": ms_id,
        "contents": contents, "readiness_state": "SUBMISSION_READY_RECOMMENDED"})
    assert r.status_code == 200, r.text
    package = r.json()["package"]
    package_id = int(package["id"])
    assert package["status"] == "READY_FOR_HUMAN_REVIEW", package
    r = client.post(f"{P}/manuscript/packages/{package_id}/approve", json={
        "actor": "Meera Krishnan", "confirm_code": package["package_code"],
        "note": "approved while export was allowed"})
    assert r.status_code == 200, r.text
    assert r.json()["package"]["status"] == "HUMAN_APPROVED_FINAL"

    # Restriction change arrives after indexing and after the human approved the package.
    _rights(client, case_id, {**ALL_ALLOWED, "tdm": "NOT_ALLOWED", "export": "NOT_ALLOWED"})

    with session_scope() as db:
        doc = db.get(models.Document, doc_id)
        assert doc.meta.get("rights_state", {}).get("state") == "BLOCKED", doc.meta
        assert "tdm_analysis" in doc.meta["rights_state"]["blocked_actions"]
        assert "export_document" in doc.meta["rights_state"]["blocked_actions"]
        assert doc.meta.get("index_invalidated_at"), "index was not marked invalidated"
        assert "embed_index" in doc.meta["rights_state"]["blocked_actions"]

    # Index/search and manuscript export now fail closed.
    r = client.get(f"{P}/projects/{code}/document-search", params={"q": "RESTRICTED_PASSAGE_ALPHA_977"})
    assert r.status_code == 200 and r.json()["count"] == 0, r.text
    r = client.get(f"{P}/projects/{code}/manuscript/export", params={"format": "markdown"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "rights_refused", r.text
    assert r.json()["error"]["dimension"] == "export"

    # The previously final-approved package is invalidated, restricted text removed, approval refused.
    r = client.get(f"{P}/manuscript/packages/{package_id}")
    assert r.status_code == 200, r.text
    invalidated = r.json()
    assert invalidated["status"] == "INVALIDATED_RIGHTS", invalidated.get("status")
    with session_scope() as db:
        stored = db.get(models.SubmissionPackage, package_id)
        assert "abstract" not in (stored.contents or {})
        assert "neutral_master_docx" not in (stored.contents or {})
    refused = {m["key"] for m in invalidated["manifest"] if m["status"] == "REFUSED_RIGHTS"}
    assert {"abstract", "neutral_master_docx"} <= refused, refused
    r = client.post(f"{P}/manuscript/packages/{package_id}/approve", json={
        "actor": "Meera Krishnan", "confirm_code": package["package_code"]})
    assert r.status_code != 200 and "invalidated" in r.text.lower(), r.text
    # Assembling a fresh package while the restriction stands also refuses the restricted artifacts.
    r = client.post(f"{P}/manuscript/projects/{code}/packages", json={
        "actor": "Meera Krishnan", "manuscript_version_id": ms_id,
        "contents": contents, "readiness_state": "SUBMISSION_READY_RECOMMENDED"})
    assert r.status_code == 200, r.text
    fresh = r.json()["package"]
    assert fresh["status"] == "ASSEMBLY_INCOMPLETE"
    fresh_refused = {m["key"] for m in fresh["manifest"] if m["status"] == "REFUSED_RIGHTS"}
    assert {"abstract", "neutral_master_docx"} <= fresh_refused, fresh_refused
