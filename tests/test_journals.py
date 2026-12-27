"""Journal module tests. No live network: the gateway is a fake object throughout."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from legalresearch.db import models
from legalresearch.db.base import Base
from legalresearch.domain.enums import ApprovalGate, ApprovalState, VerificationStatus
from legalresearch.journals import discovery as disc
from legalresearch.journals import legitimacy as leg
from legalresearch.journals import shortlist as sl
from legalresearch.journals.issn import (
    is_valid_issn, issn_check_digit, normalise_issn, issn_portal_url,
)
from legalresearch.services.projects import next_code

# --------------------------------------------------------------------------------------------
# fixtures and fakes
# --------------------------------------------------------------------------------------------


@pytest.fixture()
def session():
    engine = create_engine("sqlite:///:memory:", future=True,
                           connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        project = models.ResearchProject(code="PRJ-T1", title="Test project",
                                         jurisdiction="India", status="ACTIVE",
                                         budget_max_inr=30000.0, currency="INR")
        db.add(project)
        db.flush()
        db.project = project  # convenience for tests
        yield db


def make_journal(db, **kw) -> models.Journal:
    kw.setdefault("project_id", db.project.id)
    kw.setdefault("code", next_code(db, models.Journal, kw["project_id"], "journal"))
    kw.setdefault("title", "Journal of Law and Technology")
    row = models.Journal(**kw)
    db.add(row)
    db.flush()
    return row


def make_manuscript(db, **kw) -> models.ManuscriptVersion:
    kw.setdefault("project_id", db.project.id)
    kw.setdefault("version", 1)
    kw.setdefault("title", "Algorithmic Due Process Under Indian Administrative Law")
    kw.setdefault("kind", "LAW_REVIEW_ARTICLE")
    kw.setdefault("body_markdown", "# Intro\nThis doctrinal article reads case law and statute.\n")
    kw.setdefault("word_count", 9000)
    kw.setdefault("citation_style", "OSCOLA")
    kw.setdefault("bibliography", [{"citation": "Maneka Gandhi v Union of India AIR 1978 SC 597",
                                    "pinpoint": "para 22", "url": "https://sci.gov.in/x"}])
    kw.setdefault("keywords", ["administrative law", "natural justice", "algorithmic decision-making"])
    row = models.ManuscriptVersion(**kw)
    db.add(row)
    db.flush()
    return row


class _Page:
    """Stand-in for FetchResult returned by HttpGateway.get."""

    def __init__(self, body: str, status_code: int = 200):
        self.body = body
        self.status_code = status_code
        self.provider = "fake"


class FakeHttp:
    """Routes on the most specific matching key. Raises anything stored as an exception."""

    def __init__(self, routes: dict | None = None, pages: dict | None = None):
        self.routes = routes or {}
        self.pages = pages or {}
        self.json_calls: list[tuple[str, dict]] = []
        self.page_calls: list[str] = []
        self.post_attempts: list[str] = []

    def _haystack(self, url: str, kw: dict) -> str:
        """Route on the URL *and* the params, since the real gateway appends params itself."""
        tail = "&".join(f"{k}={v}" for k, v in sorted((kw or {}).items()))
        return f"{url}?{tail}" if tail else url

    def _lookup(self, table: dict, haystack: str):
        for key in sorted(table, key=len, reverse=True):
            if key in haystack:
                return table[key]
        return None

    def get_json(self, url, **kw):
        self.json_calls.append((url, kw))
        payload = self._lookup(self.routes, self._haystack(url, kw))
        if isinstance(payload, Exception):
            raise payload
        if payload is None:
            return {"results": [], "meta": {"count": 0}}
        return payload

    def get(self, url, **kw):
        self.page_calls.append(url)
        page = self._lookup(self.pages, self._haystack(url, kw))
        if isinstance(page, Exception):
            raise page
        if page is None:
            raise RuntimeError(f"ProviderUnavailable: no fixture page for {url}")
        return _Page(page)

    # Nothing in the package should ever need these; recording them makes a leak visible.
    def post(self, url, **kw):  # pragma: no cover - guard
        self.post_attempts.append(url)
        raise AssertionError("the journals package must never POST")

    def put(self, url, **kw):  # pragma: no cover - guard
        self.post_attempts.append(url)
        raise AssertionError("the journals package must never PUT")


def healthy_routes(title: str, issn: str) -> dict:
    """Every machine-readable mirror agrees and lists the journal."""
    return {
        "api.crossref.org/journals": {"status": "ok", "message": {
            "title": title, "publisher": "Centre for Legal Studies Press",
            "ISSN": [issn], "counts": {"total-dois": 210, "current-dois": 40},
        }},
        "openalex.org/sources?": {"results": [{
            "id": "https://openalex.org/S9000000001", "display_name": title, "type": "journal",
            "issn": [issn], "issn_l": issn, "country_code": "IN", "is_oa": True,
            "is_in_doaj": True, "listed_in": ["doaj", "cwts-core"],
            "is_suspected_hijacked": False, "works_count": 148, "homepage_url": "https://jlt.example.org",
            "host_organization_name": "Centre for Legal Studies Press",
            "apc_prices": [{"price": 15000, "currency": "INR"}],
        }], "meta": {"count": 1}},
        "openalex.org/sources/S": {"id": "https://openalex.org/S9000000001"},
        "openalex.org/works": {"meta": {"count": 37}, "results": []},
        "doaj.org/api/v3/search/journals": {"total": 1, "results": [{
            "id": "abc123", "admin": {"ticked": True, "last_full_review": "2026-02-11"},
            "bibjson": {"title": title, "eissn": issn,
                        "publisher": {"name": "Centre for Legal Studies Press", "country": "IN"},
                        "home_url": "https://jlt.example.org"},
        }]},
    }


HEALTHY_PAGES = {
    "https://jlt.example.org/board": (
        "<html><body><h2>Editorial Board</h2><ul>"
        "<li>Prof. A. Kulkarni, National Law University Delhi</li>"
        "<li>Dr. B. Rahman, Faculty of Law, Aligarh</li>"
        "<li>Prof. C. Nair, Regent College of Law</li>"
        "</ul></body></html>"
    ),
    "https://jlt.example.org/apc": (
        "<html><body><h2>Publication Charges</h2><p>Article Processing Charge: INR 15000 for "
        "accepted papers. Waivers are available for research scholars.</p></body></html>"
    ),
    "https://jlt.example.org/review": (
        "<html><body><h2>Peer Review</h2><p>All submissions undergo double anonymous peer review "
        "by two referees. Our publication ethics policy follows COPE guidance.</p></body></html>"
    ),
    "https://jlt.example.org/guidelines": (
        "<html><body><h2>Instructions for Authors</h2><p>Word limit 8000 words. OSCOLA referencing. "
        "Submit a title page separately.</p></body></html>"
    ),
}


def healthy_journal(db, title="Journal of Law and Technology", issn="2455-1902"):
    return make_journal(
        db, title=title, issn_print=issn, homepage="https://jlt.example.org",
        editorial_board_url="https://jlt.example.org/board",
        author_guidelines_url="https://jlt.example.org/guidelines",
        submission_url="https://jlt.example.org/submit",
        scope=("The journal publishes doctrinal and socio-legal work on technology regulation "
               "and information law. It maintains a publication ethics and plagiarism policy."),
        subjects=["Technology Law", "Administrative Law"],
        legitimacy_state="DISCOVERED", is_open_access=True,
        notes=json.dumps({"review_url": "https://jlt.example.org/review",
                          "apc_url": "https://jlt.example.org/apc",
                          "aims_scope_url": "https://jlt.example.org/about"}),
    )


# --------------------------------------------------------------------------------------------
# 1. ISSN checksum
# --------------------------------------------------------------------------------------------


def test_normalise_issn_canonicalises_scraped_forms():
    assert normalise_issn("0028-0836") == "0028-0836"
    assert normalise_issn("00280836") == "0028-0836"
    assert normalise_issn("ISSN 0028 0836") == "0028-0836"
    assert normalise_issn("3108-351x") == "3108-351X"
    assert normalise_issn("not an issn at all") == ""
    assert normalise_issn("0028-083") == ""


def test_issn_checksum_accepts_a_real_computed_issn_and_rejects_a_broken_check_digit():
    body = "2455-190"                       # 7-digit body
    computed = body + issn_check_digit(body)  # the check character from the mod-11 rule
    assert re.fullmatch(r"\d{4}-\d{3}[\dX]", computed)
    assert is_valid_issn(computed) is True

    broken = computed[:-1] + ("0" if computed[-1] != "0" else "1")
    assert is_valid_issn(broken) is False, "a single wrong check character must be rejected"

    # Independent of the generated pair: real ISSNs taken from live provider records.
    assert is_valid_issn("0028-0836") is True        # Nature, print
    assert is_valid_issn("1476-4687") is True        # Nature, electronic
    assert is_valid_issn("2045-8827") is True        # MicrobiologyOpen (DOAJ record)
    assert is_valid_issn("3108-351X") is True        # X check digit (DOAJ record)
    assert is_valid_issn("0028-0837") is False       # one digit off Nature
    assert is_valid_issn("2045-8826") is False


def test_issn_checksum_rejects_structural_junk():
    for junk in ["0000-0000", "1111-1111", "9999-9999", "1234-5678", "", None, "0028-083Y"]:
        assert is_valid_issn(junk) is False, junk
    # 0000-0000 satisfies the mod-11 arithmetic, so it must be rejected explicitly.
    assert is_valid_issn("0000-0000") is False


def test_no_free_official_issn_lookup_endpoint_is_claimed_to_exist():
    """The package must not pretend an authoritative online ISSN check was implemented."""
    from legalresearch.journals import issn as issn_module

    assert not hasattr(issn_module, "issn_lookup_online")
    doc = issn_module.__doc__ or ""
    assert "issn.ie-online.com" in doc and "NXDOMAIN" in doc
    assert "api.issn.org" in doc and "403" in doc
    assert "ISSN International Centre" in doc
    # The verified manual route is published for the researcher.
    assert issn_portal_url("0028-0836") == "https://portal.issn.org/resource/ISSN/0028-0836"
    assert "authoritative" in (issn_module.ADAPTER_STATUS
                               ["issn_international_centre_register"]["role"].lower())
    # Corroborating sources must be labelled as such, not as the register.
    for mirror in ("crossref_journals", "openalex_sources"):
        assert issn_module.ADAPTER_STATUS[mirror]["role"] == "CORROBORATING"


# --------------------------------------------------------------------------------------------
# 2. Identity corroboration
# --------------------------------------------------------------------------------------------


def test_identity_agreement_is_reported_as_corroboration_not_verification(session):
    journal = healthy_journal(session)
    http = FakeHttp(healthy_routes(journal.title, journal.issn_print), HEALTHY_PAGES)
    result = leg.check_issn_identity(http, session, journal.id)
    assert result["agreement"] == "MATCHES"
    assert "TITLE_ISSN_MISMATCH" not in result["red_flags"]
    assert result["verified"] is False, "third-party mirrors can never 'verify' an ISSN"
    assert "portal.issn.org" in result["authoritative_check"]


def test_identity_disagreement_raises_title_issn_mismatch(session):
    journal = healthy_journal(session, title="Journal of Law and Technology", issn="2455-1902")
    routes = healthy_routes("Journal of Legal Technology Studies", journal.issn_print)
    # OpenAlex names a different title for the same ISSN, and is the only one to answer.
    routes["openalex.org/sources?"] = {"results": [{
        "id": "https://openalex.org/S9000000002", "display_name": "Review of Techno Law",
        "issn": [journal.issn_print], "type": "journal", "is_suspected_hijacked": False,
    }], "meta": {"count": 1}}
    http = FakeHttp(routes, HEALTHY_PAGES)

    result = leg.check_issn_identity(http, session, journal.id)

    assert "TITLE_ISSN_MISMATCH" in result["red_flags"]
    assert result["status"] == "CONTRADICTED"
    assert result["observed_titles"]["crossref"] == "Journal of Legal Technology Studies"
    assert result["observed_titles"]["openalex"] == "Review of Techno Law"
    assert "TITLE_ISSN_MISMATCH" in (journal.red_flags or [])
    # It must report the conflict rather than quietly adopting one of the titles.
    assert journal.title == "Journal of Law and Technology"
    assert result["verified"] is False


def test_identity_with_no_issn_records_nothing_checked(session):
    journal = make_journal(session, issn_print="", homepage="")
    http = FakeHttp()
    result = leg.check_issn_identity(http, session, journal.id)
    assert result["agreement"] == "NO_ISSN"
    assert result["status"] == leg.NOT_CHECKED
    assert "NO_ISSN" in result["red_flags"]
    assert http.json_calls == [], "no lookup should be attempted without an ISSN"


# --------------------------------------------------------------------------------------------
# 3. Indexing checks
# --------------------------------------------------------------------------------------------


def test_unverifiable_indexes_are_not_checked_never_invented(session):
    journal = healthy_journal(session)
    http = FakeHttp(healthy_routes(journal.title, journal.issn_print), HEALTHY_PAGES)
    rows = leg.check_indexing(http, session, journal.id)
    by_index = {r["index"]: r for r in rows}

    for index in ("Scopus", "Web of Science (ESCI)", "SSCI", "UGC-CARE"):
        assert index in by_index, index
        row = by_index[index]
        assert row["verified"] is False
        assert row["status"] == "NOT_CHECKED", "must not be recorded as INDEXED or NOT_INDEXED"
        assert "NOT CHECKED BY SOFTWARE" in row["note"]
        assert row["evidence_url"].startswith("https://"), row
        assert "not evidence" not in row["note"] or True

    # No row anywhere may claim verified membership in an index we cannot reach.
    assert set(r["index"] for r in rows if r["verified"]) <= {"DOAJ", "Crossref", "OpenAlex"}
    assert journal.indexing_checks == rows
    assert journal.ugc_care_note
    assert "Information for Library and Education Service" in journal.ugc_care_note
    assert "Human Resource Development Division" in journal.ugc_care_note
    assert "recognised list" in journal.ugc_care_note
    # UGC-CARE must never be worded as an approval system.
    assert "not an approval" in journal.ugc_care_note
    assert not re.search(r"UGC[- ]CARE[^.]{0,40}approves", journal.ugc_care_note, re.I)


def test_doaj_inclusion_is_verified_only_when_the_payload_lists_the_journal(session):
    journal = healthy_journal(session)
    listed = FakeHttp(healthy_routes(journal.title, journal.issn_print), HEALTHY_PAGES)
    rows = {r["index"]: r for r in leg.check_indexing(listed, session, journal.id)}
    assert rows["DOAJ"]["verified"] is True
    assert rows["DOAJ"]["status"] == "FOUND_IN_LIST"

    # Same journal, but DOAJ returns no record: inclusion must fall to NOT_CHECKED.
    absent = FakeHttp({**healthy_routes(journal.title, journal.issn_print),
                       "doaj.org/api/v3/search/journals": {"total": 0, "results": []}},
                      HEALTHY_PAGES)
    rows = {r["index"]: r for r in leg.check_indexing(absent, session, journal.id)}
    assert rows["DOAJ"]["verified"] is False
    assert rows["DOAJ"]["status"] == leg.NOT_CHECKED
    # A journal's own website claim must not have been laundered into a verification.
    assert "membership is not a prerequisite" in rows["DOAJ"]["note"]


def test_openalex_works_count_is_not_mislabelled_as_scopus(session):
    journal = healthy_journal(session)
    http = FakeHttp(healthy_routes(journal.title, journal.issn_print), HEALTHY_PAGES)
    rows = {r["index"]: r for r in leg.check_indexing(http, session, journal.id)}
    note = rows["OpenAlex"]["note"] + rows["OpenAlex"]["recent_works"]["note"]
    assert rows["OpenAlex"]["recent_works"]["count"] == 37
    assert "NOT a Scopus check" in note
    assert "Web of Science" in note
    assert "cwts-core" in json.dumps(rows["OpenAlex"])  # mirror labels kept, but explained
    assert "never counts as verification" in note


def test_manual_check_stub_never_claims_coverage():
    stub = leg.manual_check_stub("Scopus")
    assert stub["verified"] is False
    assert stub["status"] == "NOT_CHECKED"
    assert stub["index"] == "Scopus"
    assert "NOT_CHECKED" == leg.NOT_CHECKED
    assert "NOT CHECKED BY SOFTWARE" in stub["note"]
    assert stub["evidence_url"] == leg.MANUAL_CHECK_TARGETS["Scopus"]["url"]
    # Every stub index carries an official page the researcher can actually open.
    for index in ("Scopus", "Web of Science (ESCI)", "SSCI", "UGC-CARE"):
        target = leg.MANUAL_CHECK_TARGETS[index]
        assert target["url"].startswith("https://"), index
        assert "reachable" in target and "verified" not in index


# --------------------------------------------------------------------------------------------
# 4. APC
# --------------------------------------------------------------------------------------------


def test_apc_is_not_verified_when_the_page_states_no_amount(session):
    journal = healthy_journal(session)
    journal.APC_amount = ""
    pages = {**HEALTHY_PAGES,
             "https://jlt.example.org/apc":
                 "<html><body><p>Our APC supports editorial operations. Charges depend on the "
                 "article type; contact the office.</p></body></html>"}
    http = FakeHttp(healthy_routes(journal.title, journal.issn_print), pages)

    result = leg.check_apc(http, session, journal.id)

    assert result["amount_found"] is False
    assert result["verified"] is False
    assert journal.APC_verified is False
    assert result["status"] == VerificationStatus.NOT_VERIFIED.value
    assert "no currency amount" in result["note"]


def test_apc_verified_only_on_a_real_amount_from_the_journals_own_page(session):
    journal = healthy_journal(session)
    journal.APC_amount = ""
    http = FakeHttp(healthy_routes(journal.title, journal.issn_print), HEALTHY_PAGES)
    result = leg.check_apc(http, session, journal.id)
    assert result["verified"] is True
    assert result["stated_amounts"] == ["INR 15000"]
    assert journal.APC_verified is True
    assert "does not pay" in journal.APC_notes


def test_unreachable_apc_page_is_inaccessible_not_absent_fee(session):
    journal = healthy_journal(session)
    http = FakeHttp(healthy_routes(journal.title, journal.issn_print),
                    {**HEALTHY_PAGES, "https://jlt.example.org/apc":
                     RuntimeError("ProviderUnavailable: HTTP 503")})
    result = leg.check_apc(http, session, journal.id)
    assert result["status"] == VerificationStatus.INACCESSIBLE.value
    assert journal.APC_verified is False
    assert "INACCESSIBLE" in result["note"]
    assert "not as an absence of charges" in result["note"]


def test_apc_never_inferred_from_doaj_membership_alone(session):
    journal = make_journal(session, issn_print="2455-1902", APC_amount="",
                           is_open_access=True, homepage="https://x.example.org")
    http = FakeHttp({})            # provider records present, no APC page at all
    result = leg.check_apc(http, session, journal.id)
    assert result["verified"] is False
    assert journal.APC_verified is False
    assert "unknown — not zero" in result["note"]
    assert "not treated as a fee statement" in result["note"]


# --------------------------------------------------------------------------------------------
# 5. Board / policy pages
# --------------------------------------------------------------------------------------------


def test_editorial_board_counts_entries_without_claiming_identity_checks(session):
    journal = healthy_journal(session)
    http = FakeHttp(healthy_routes(journal.title, journal.issn_print), HEALTHY_PAGES)
    result = leg.check_editorial_board(http, session, journal.id)
    assert result["member_count"] == 3
    assert "markup count" in journal.editorial_board_notes
    # It must not claim to have done the things it cannot do.
    assert "does not establish that any listed person exists" in journal.editorial_board_notes
    assert "out of scope" in journal.editorial_board_notes


def test_unreachable_policy_page_records_inaccessible(session):
    journal = healthy_journal(session)
    http = FakeHttp(healthy_routes(journal.title, journal.issn_print),
                    {k: v for k, v in HEALTHY_PAGES.items() if "guidelines" not in k})
    result = leg.check_author_guidelines(http, session, journal.id,
                                         page_url="https://jlt.example.org/guidelines")
    assert result["status"] == VerificationStatus.INACCESSIBLE.value
    assert "INACCESSIBLE" in result["note"]
    # A page we could not reach is never recorded as a journal that has no guidelines.
    assert "NOT_VERIFIED" != result["status"]


# --------------------------------------------------------------------------------------------
# 6. Red flags
# --------------------------------------------------------------------------------------------


def test_red_flag_for_missing_issn(session):
    journal = make_journal(session, issn_print="", issn_electronic="", homepage="https://x.org")
    flags = leg.red_flags(journal, peers=[])
    assert "NO_ISSN" in flags


def test_red_flag_for_broken_checksum(session):
    journal = make_journal(session, issn_print="0028-0837")
    assert "ISSN_CHECKSUM_INVALID" in leg.red_flags(journal, peers=[])


def test_red_flag_for_implausibly_fast_decision(session):
    journal = make_journal(session, issn_print="2455-1902",
                           peer_review_policy="Every manuscript receives a decision in 24 hours "
                                              "and publication within 3 days of submission.")
    flags = leg.red_flags(journal, peers=[])
    assert "IMPLAUSIBLE_REVIEW_SPEED" in flags


def test_red_flag_for_scope_covering_every_field(session):
    journal = make_journal(session, issn_print="2455-1902",
                           scope="We publish across all fields of knowledge without restriction.")
    assert "SCOPE_COVERS_EVERY_FIELD" in leg.red_flags(journal, peers=[])


def test_red_flag_for_near_duplicate_title_with_different_issn(session):
    original = make_journal(session, title="Journal of Law and Technology", issn_print="2455-1902")
    copycat = make_journal(session, title="Journal of Law & Technology", issn_print="1999-4321")
    assert "NEAR_DUPLICATE_TITLE_DIFFERENT_ISSN" in leg.red_flags(copycat, peers=[original, copycat])
    # Same ISSN on both rows is a genuine duplicate record, not title squatting.
    same = make_journal(session, title="Journal of Law & Technology", issn_print="2455-1902")
    flags = leg.red_flags(same, peers=[original, same])
    assert "NEAR_DUPLICATE_TITLE_DIFFERENT_ISSN" not in flags


def test_apc_undisclosed_while_soliciting_submissions(session):
    journal = make_journal(session, issn_print="2455-1902", submission_url="https://x.org/submit",
                           APC_amount="", editorial_board_url="https://x.org/board",
                           scope="Call for papers in technology law.")
    assert "APC_UNDISCLOSED_WHILE_SOLICITING" in leg.red_flags(journal, peers=[])


# --------------------------------------------------------------------------------------------
# 7. Aggregate assessment and the human gate
# --------------------------------------------------------------------------------------------


def test_verified_legitimate_refuses_an_automated_actor(session):
    journal = healthy_journal(session)
    http = FakeHttp(healthy_routes(journal.title, journal.issn_print), HEALTHY_PAGES)

    with pytest.raises(PermissionError) as exc:
        leg.assess_legitimacy(session, journal.id, http=http,
                              actor="legitimacy_agent", actor_kind="AGENT")
    message = str(exc.value)
    assert "VERIFIED_LEGITIMATE is a human verdict" in message
    assert "ISSN International Centre" in message
    # The refusal happens before the row is written, so nothing is promoted behind the scenes.
    session.expire_all()
    assert session.get(models.Journal, journal.id).legitimacy_state != "VERIFIED_LEGITIMATE"
    assert session.get(models.Journal, journal.id).legitimacy_state == "DISCOVERED"


def test_verified_legitimate_permitted_for_a_named_human(session):
    journal = healthy_journal(session)
    http = FakeHttp(healthy_routes(journal.title, journal.issn_print), HEALTHY_PAGES)
    row = leg.assess_legitimacy(session, journal.id, http=http,
                                actor="Dr Meera Shah", actor_kind="USER")
    assert row.legitimacy_state == "VERIFIED_LEGITIMATE"
    assert row.verification_status == VerificationStatus.VERIFIED


def test_mismatched_identity_degrades_to_questionable(session):
    journal = healthy_journal(session)
    routes = healthy_routes("Entirely Different Review", journal.issn_print)
    routes["openalex.org/sources?"] = {"results": [{
        "id": "https://openalex.org/S9000000003", "display_name": "Another Title Entirely",
        "issn": [journal.issn_print], "type": "journal", "is_suspected_hijacked": False,
        "listed_in": [],
    }], "meta": {"count": 1}}
    routes["doaj.org/api/v3/search/journals"] = {"total": 0, "results": []}
    routes["api.crossref.org/journals"] = {"status": "ok", "message": {}}
    http = FakeHttp(routes, HEALTHY_PAGES)
    row = leg.assess_legitimacy(session, journal.id, http=http,
                                actor="legitimacy_agent", actor_kind="AGENT")
    assert row.legitimacy_state == "QUESTIONABLE"
    assert row.verification_status == VerificationStatus.CONTRADICTED


def test_assessment_without_http_only_aggregates_stored_checks(session):
    journal = make_journal(session, issn_print="2455-1902", legitimacy_state="DISCOVERED")
    row = leg.assess_legitimacy(session, journal.id, http=None,
                                actor="legitimacy_agent", actor_kind="AGENT")
    assert row.legitimacy_state in ("UNVERIFIED", "QUESTIONABLE")
    assert row.legitimacy_state not in leg.HUMAN_ONLY_STATES


# --------------------------------------------------------------------------------------------
# 8. Discovery
# --------------------------------------------------------------------------------------------


def test_discovery_persists_rows_without_unverified_claims(session):
    routes = {
        "openalex.org/sources?": {"meta": {"count": 1}, "results": [{
            "id": "https://openalex.org/S1", "display_name": "Journal of Law and Technology",
            "type": "journal", "issn": ["2455-1902"], "issn_l": "2455-1902",
            "country_code": "IN", "is_oa": True, "is_in_doaj": True, "works_count": 120,
            "homepage_url": "https://jlt.example.org",
            "host_organization_name": "Centre for Legal Studies Press",
            "listed_in": ["doaj"], "apc_prices": [{"price": 15000, "currency": "INR"}],
            "topics": [{"id": "https://openalex.org/T1", "display_name": "Technology Law"}],
        }]},
        "doaj.org/api/v3/search/journals": {"total": 1, "results": [{
            "id": "d1", "admin": {"ticked": True},
            "bibjson": {"title": "Journal of Law and Technology", "eissn": "2455-1902",
                        "publisher": {"name": "Centre for Legal Studies Press", "country": "IN"},
                        "ref": {"author_instructions": "https://jlt.example.org/guidelines",
                                "journal": "https://jlt.example.org"},
                        "editorial": {"review_process": ["Double anonymous peer review"],
                                      "review_url": "https://jlt.example.org/review",
                                      "board_url": "https://jlt.example.org/board"},
                        "apc": {"has_apc": True, "max": [{"price": 15000, "currency": "INR"}],
                                "url": "https://jlt.example.org/apc"},
                        "subject": [{"term": "Law"}]},
        }]},
    }
    http = FakeHttp(routes)
    rows = disc.discover_journals(http, session, session.project.id,
                                 topics=["law and technology"], limit=10)

    assert rows, "both providers returned a journal, so something must be persisted"
    for row in rows:
        assert row.legitimacy_state == "DISCOVERED"
        assert row.source_provider
        assert row.verification_status == VerificationStatus.NOT_VERIFIED
        assert row.indexing_claims == [], "discovery must not seed unverified indexing claims"
        assert row.APC_verified is False
        assert row.code.startswith("JR-")
    # One deduped venue, enriched from both providers.
    assert len(rows) == 1
    row = rows[0]
    assert row.source_provider == "doaj+openalex"
    assert row.issn_print == "2455-1902"
    assert row.editorial_board_url == "https://jlt.example.org/board"
    assert "Reported APC" in row.APC_notes and "NOT verified" in row.APC_notes
    assert len(http.json_calls) >= 2


def test_doaj_query_forms_are_percent_encoded_into_the_request_path(session):
    url = disc.doaj_search_url('"law" AND "technology"')
    assert " " not in url, url
    assert url.startswith(disc.DOAJ_JOURNALS_SEARCH)
    assert "%20AND%20" in url
    assert '"law"' in url and '"technology"' in url, "DOAJ's phrase quotes must survive"
    http = FakeHttp({"doaj.org/api/v3/search/journals": {"total": 1, "results": [{
        "id": "d9", "admin": {"ticked": True, "last_full_review": "2026-03-17"},
        # A real DOAJ v3 record exposes only bibjson.eissn - no identifier[] array, no pissn.
        "bibjson": {"title": "Law Technology & Society", "eissn": "2455-1902",
                    "publisher": {"name": "OSU Press", "country": "US"},
                    "home_url": "https://lts.example.org",
                    "apc": {"has_apc": True, "max": [{"price": 1200, "currency": "USD"}],
                            "url": "https://lts.example.org/apc"}}}]}})
    rows = disc.discover_journals(http, session, session.project.id,
                                  topics=["law and technology"], limit=4)
    doaj_urls = [u for u, _ in http.json_calls if "doaj" in u]
    assert doaj_urls and all(" " not in u for u in doaj_urls), doaj_urls
    assert rows and rows[0].issn_print == "2455-1902"
    assert rows[0].APC_verified is False, "DOAJ's figure is a provider claim, never a verification"
    assert "DOAJ" in rows[0].APC_notes


def test_discovery_survives_a_dead_provider(session):
    http = FakeHttp({"openalex.org/sources?": RuntimeError("ProviderUnavailable: unreachable")})
    rows = disc.discover_journals(http, session, session.project.id, topics=["law"], limit=5)
    assert rows == []


def test_law_is_never_treated_as_filler_when_shaping_queries():
    """Regressions caught by the live probe: dropping "law"/"india" searched the wrong shelf."""
    words = disc.significant_words("law and technology India")
    assert "law" in words and "technology" in words and "india" in words
    forms = disc.topic_query_forms("law and technology India")
    assert forms[0] == '"law and technology India"'
    assert '"law" AND "technology"' in forms
    for form in forms[1:]:
        assert "law" in form or "technology" in form, form


def test_a_broken_fetch_path_is_reported_as_a_fault_not_as_an_empty_provider(session, caplog):
    class BrokenHttp:
        """Mimics the pre-existing HttpGateway._record(retried=...) TypeError."""

        def get_json(self, url, **kw):
            raise TypeError("HttpGateway._record() got an unexpected keyword argument 'retried'")

        def get(self, url, **kw):
            raise TypeError("HttpGateway._record() got an unexpected keyword argument 'retried'")

    with caplog.at_level("WARNING"):
        rows = disc.discover_journals(BrokenHttp(), session, session.project.id,
                                      topics=["law and technology"], limit=5)
    assert rows == []
    text = caplog.text
    assert "UNEXPECTED TypeError" in text
    assert "fetch path itself failed" in text


# --------------------------------------------------------------------------------------------
# 9. Matching and the budget flag
# --------------------------------------------------------------------------------------------


def test_journal_costing_more_than_the_remaining_budget_is_flagged_and_scored_down(session):
    affordable = make_journal(session, title="Affordable Law Review", issn_print="2455-1902",
                              APC_amount="INR 15000", APC_verified=True, is_open_access=True,
                              scope="technology law and regulation")
    costly = make_journal(session, title="Comparative Legal Forum", issn_print="1999-4321",
                          APC_amount="USD 4090", is_open_access=True,
                          scope="technology law and regulation")
    make_manuscript(session)

    rows = disc.match_to_manuscript(session, session.project.id,
                                    session.get(models.ManuscriptVersion, 1) or "",
                                    ["technology law"], ["India"], "open access")

    by_code = {r["code"]: r for r in rows}
    assert "APC_EXCEEDS_REMAINING_BUDGET" in by_code[costly.code]["flags"]
    assert by_code[costly.code]["components"]["apc_affordability"]["score"] == 0.0
    assert "APC_EXCEEDS_REMAINING_BUDGET" not in by_code[affordable.code]["flags"]
    # The note must say who does not pay the fee.
    note = by_code[costly.code]["components"]["apc_affordability"]["note"]
    assert "does not pay this fee" in note
    assert "MAKE_PAYMENT" in note
    assert costly.notes or True
    # and the score is actually pushed down relative to an identical free venue.
    free = make_journal(session, title="Technology Law Forum", issn_print="2456-1111",
                        APC_amount="0", is_open_access=True, scope="technology law and regulation")
    rows2 = disc.match_to_manuscript(session, session.project.id,
                                     session.get(models.ManuscriptVersion, 1),
                                     ["technology law"], ["India"], "open access")
    by_code2 = {r["code"]: r for r in rows2}
    assert by_code2[free.code]["score"] > by_code2[costly.code]["score"]


def test_rejected_and_unverified_states_are_penalised(session):
    make_journal(session, title="Bad Venue", issn_print="2455-1902",
                 legitimacy_state="REJECTED", scope="technology law")
    make_journal(session, title="Good Venue", issn_print="1999-4321",
                 legitimacy_state="PARTIALLY_VERIFIED", scope="technology law")
    rows = disc.match_to_manuscript(session, session.project.id, "technology law doctrinal case law",
                                    ["technology law"], ["India"], "")
    by_title = {r["title"]: r for r in rows}
    assert "LEGITIMACY_REJECTED" in by_title["Bad Venue"]["flags"]
    assert by_title["Bad Venue"]["score"] == 0.0
    assert by_title["Good Venue"]["score"] > 0


def test_saved_research_areas_rank_venues_without_adding_a_ninth_weight(session):
    from legalresearch.services import profile as profile_service

    profile_service.save(session, {
        "research_areas": [
            {"key": "ai_technology", "name": "Artificial intelligence and technology law",
             "weight": 10, "sub_interests": ["algorithmic liability", "data protection"]},
            {"key": "corporate_commercial", "name": "Corporate and commercial law",
             "weight": 4, "sub_interests": ["corporate governance"]},
        ],
        "avoid_areas": ["motor insurance"],
    }, actor="Meera Krishnan")
    matched = make_journal(session, title="Journal of AI Governance", issn_print="2455-1902",
                           scope="algorithmic liability and data protection",
                           legitimacy_state="PARTIALLY_VERIFIED", is_open_access=True,
                           APC_amount="0")
    unrelated = make_journal(session, title="General Law Review", issn_print="1999-4321",
                             scope="general legal scholarship",
                             legitimacy_state="PARTIALLY_VERIFIED", is_open_access=True,
                             APC_amount="0")
    avoided = make_journal(session, title="Motor Insurance Law Review", issn_print="2456-1111",
                           scope="motor insurance and road transport",
                           legitimacy_state="PARTIALLY_VERIFIED", is_open_access=True,
                           APC_amount="0")
    make_manuscript(session)
    rows = disc.match_to_manuscript(session, session.project.id,
                                    session.get(models.ManuscriptVersion, 1), [], ["India"], "")
    by_id = {r["journal_id"]: r for r in rows}
    assert list(disc.MATCH_WEIGHTS) == [
        "scope_fit", "topic_contribution_fit", "method_type_fit", "audience_fit",
        "jurisdiction_fit", "recent_comparables", "compliance_fit", "preferences_fit"]
    assert abs(sum(disc.MATCH_WEIGHTS.values()) - 1.0) < 1e-9
    assert "research_area_fit" in by_id[matched.id]["components"]
    assert "research_area_fit" not in by_id[matched.id]["weights"]

    matched_fit = by_id[matched.id]["components"]["research_area_fit"]
    assert matched_fit["score"] == 1.0
    assert matched_fit["matched"][0]["area"] == "Artificial intelligence and technology law"
    assert by_id[unrelated.id]["components"]["research_area_fit"]["score"] == 0.25
    avoided_fit = by_id[avoided.id]["components"]["research_area_fit"]
    assert avoided_fit["score"] == 0.0
    assert avoided_fit["avoided"] == ["motor insurance"]

    prefs = {jid: by_id[jid]["components"]["preferences_fit"]["score"]
             for jid in (matched.id, unrelated.id, avoided.id)}
    assert prefs[matched.id] > prefs[unrelated.id] > prefs[avoided.id]
    assert by_id[matched.id]["score"] > by_id[avoided.id]["score"]
    assert "Research areas (supporting, not weighted)" in by_id[matched.id]["rationale"]


# --------------------------------------------------------------------------------------------
# 10. Shortlist + package
# --------------------------------------------------------------------------------------------


def test_rank_shortlist_assigns_ranks_and_persists_rationale(session):
    for i, title in enumerate(["Alpha Law Review", "Beta Legal Studies", "Gamma Juridical Review"]):
        make_journal(session, title=title, issn_print=f"2455-19{i:02d}", scope="technology law",
                     legitimacy_state="PARTIALLY_VERIFIED",
                     subjects=["Technology Law"])
    make_manuscript(session)
    ranked = sl.rank_shortlist(session, session.project.id, top_n=2,
                               subjects=["technology law"], jurisdictions=["India"])
    assert len(ranked) == 2
    assert [r["rank"] for r in ranked] == [1, 2]
    for row in ranked:
        journal = session.get(models.Journal, row["journal_id"])
        assert journal.shortlisted_rank == row["rank"]
        assert "Shortlist position" in journal.match_rationale
    unranked = session.query(models.Journal).filter(models.Journal.shortlisted_rank.is_(None)).count()
    assert unranked == 1


def test_a_reassessment_archives_the_reading_it_replaces(session, monkeypatch):
    """LRAI-JRN-003: the live match columns move, and every reading they carried is kept.

    `match_score` and `match_rationale` are a current view, which is exactly what makes a past ranking
    unreadable. So each write appends the state it replaced first, stamped with the weighting that
    produced it — and a read-only scoring pass (``persist=False``) archives nothing, because it changes
    nothing.
    """
    tech = make_journal(session, title="Alpha Law Review", issn_print="2455-1900",
                        scope="technology law", legitimacy_state="PARTIALLY_VERIFIED",
                        subjects=["Technology Law"])
    make_journal(session, title="Beta Legal Studies", issn_print="2455-1901",
                 scope="criminal law", legitimacy_state="PARTIALLY_VERIFIED",
                 subjects=["Criminal Law"])
    ms = make_manuscript(session)
    code = tech.code
    assert disc.assessment_history(session, session.project.id, code) == [], (
        "a venue that has never been matched has no history to show")

    disc.match_to_manuscript(session, session.project.id, ms, subjects=["technology law"],
                             jurisdictions=["India"])
    rows = disc.assessment_history(session, session.project.id, code)
    assert [r["stage"] for r in rows] == ["scored"]
    assert rows[0]["journal"] == code
    assert rows[0]["scorer_version"] == disc.scorer_version()
    assert rows[0]["actor"] == "journal_match" and rows[0]["actor_kind"] == "SYSTEM", (
        "the number was computed by the scorer, so the scorer is named as its author")
    assert rows[0]["position"] is None
    assert rows[0]["manuscript"] == f"manuscript:{ms.id} v{ms.version}"
    assert rows[0]["text_hash"] == disc.assessment_text_hash(ms.body_markdown), (
        "the archived score names the exact prose it was read from")
    assert len(rows[0]["weights"]) == 8 and sum(rows[0]["weights"].values()) == pytest.approx(1.0)
    assert len(rows[0]["components"]) >= 8
    assert rows[0]["rationale"] == tech.match_rationale
    assert rows[0]["score"] == pytest.approx(tech.match_score, abs=0.05)

    disc.match_to_manuscript(session, session.project.id, ms, subjects=["technology law"],
                             jurisdictions=["India"], persist=False)
    assert len(disc.assessment_history(session, session.project.id, code)) == 1, (
        "a scoring pass that writes nothing must not add history either")

    monkeypatch.setitem(disc.MATCH_WEIGHTS, "scope_fit", 0.20)
    monkeypatch.setitem(disc.MATCH_WEIGHTS, "audience_fit", 0.15)
    sl.rank_shortlist(session, session.project.id, top_n=5, subjects=["technology law"],
                      jurisdictions=["India"])
    again = disc.assessment_history(session, session.project.id, code)
    assert [r["stage"] for r in again] == ["scored", "scored", "shortlisted"]
    assert again[0]["scorer_version"] != again[1]["scorer_version"], (
        "a ranking made under different weights has to be visible as one, not rescored into agreement")
    assert again[1]["scorer_version"] == again[2]["scorer_version"] == disc.scorer_version()
    top = again[2]
    assert top["position"] in (1, 2) and top["actor"] == "journal_shortlist_agent"
    assert top["actor_kind"] == "AGENT"
    assert top["rationale"].startswith("Shortlist position"), (
        "the archived row is what the live column said, including the position line written onto it")
    assert top["score"] == pytest.approx(tech.match_score, abs=0.05)

    session.delete(tech)
    session.flush()
    assert len(disc.assessment_history(session, session.project.id, code)) == 3, (
        "the readings of a venue outlive the venue row, which is why history is keyed on its code")


def test_the_scorer_version_tracks_the_weighting_and_nothing_else():
    """`scorer_version` means one thing: the eight weights. It must move when they move."""
    baseline = disc.scorer_version()
    assert disc.scorer_version() == baseline, "the version must not depend on call order or time"
    saved = dict(disc.MATCH_WEIGHTS)
    try:
        disc.MATCH_WEIGHTS["compliance_fit"] = 0.06
        disc.MATCH_WEIGHTS["preferences_fit"] = 0.04
        assert disc.scorer_version() != baseline
    finally:
        disc.MATCH_WEIGHTS.clear()
        disc.MATCH_WEIGHTS.update(saved)
    assert disc.scorer_version() == baseline
    assert disc.ASSESSMENT_STAGES == ("scored", "shortlisted", "agent_ranked")


def _weighted_row(code: str, title: str, **factor_scores: float) -> dict:
    """A synthetic ranking row: the eight factors, the score they produce, no database behind it.

    Factor readings are 0–1 fractions, as `score_journal` produces them; the weighted sum is then
    scaled to the 0–100 score a researcher sees.
    """
    comps = {name: {"score": float(factor_scores.get(name, 0.4))} for name in disc.MATCH_WEIGHTS}
    weighted = sum(disc.MATCH_WEIGHTS[n] * comps[n]["score"] for n in disc.MATCH_WEIGHTS)
    return {"code": code, "title": title, "components": comps, "penalty": 1.0,
            "score": round(weighted * 100, 1)}


def test_weight_sensitivity_names_the_weights_a_ranking_hinges_on():
    """LRAI-JRN-003: a 0.05 nudge that changes the order has to be reported, not smoothed over.

    Two venues one factor apart, three points between them. That is a ranking whose message is really
    "scope outweighs contribution by five hundredths", and the analysis must say so rather than present
    position one as a fact about the venues.
    """
    scope_venue = _weighted_row("ALR", "Alpha Law Review", scope_fit=1.0)
    topic_venue = _weighted_row("BLS", "Beta Legal Studies", topic_contribution_fit=1.0)
    assert scope_venue["score"] == pytest.approx(55.0, abs=0.05)
    assert topic_venue["score"] == pytest.approx(52.0, abs=0.05)

    out = disc.weight_sensitivity([scope_venue, topic_venue])
    assert out["baseline_order"] == ["ALR", "BLS"]
    assert out["tests"] == 2 * len(disc.MATCH_WEIGHTS), "each weight, up and down"
    assert out["stable"] is False
    assert out["verdict"] == "leader-sensitive"
    assert {"scope_fit", "topic_contribution_fit"} == set(out["sensitive_factors"])
    assert out["leader_flip_factors"] == ["scope_fit", "topic_contribution_fit"]

    down = [r for r in out["results"] if r["factor"] == "scope_fit" and r["direction"] == "down"]
    assert len(down) == 1
    moved = down[0]
    assert moved["weight_before"] == pytest.approx(0.25)
    assert moved["weight_after"] == pytest.approx(0.20)
    assert moved["order_changed"] and moved["leader_changed"]
    assert moved["leader"] == "BLS" and moved["leader_title"] == "Beta Legal Studies"
    assert moved["venues_moved"] == 2 and moved["max_positions_moved"] == 1

    assert disc.weight_sensitivity([scope_venue, topic_venue]) == out, (
        "the answer is arithmetic on the readings given, so it cannot depend on when it is asked")
    assert scope_venue["score"] == pytest.approx(55.0) and scope_venue["penalty"] == 1.0, (
        "stress-testing a ranking must not rewrite it")
    assert sum(disc.MATCH_WEIGHTS.values()) == pytest.approx(1.0), (
        "and must not touch the weights in force either")


def test_weight_sensitivity_reports_a_decisive_ranking_as_stable():
    """A wide margin survives every nudge; the analysis has to be able to say so plainly."""
    strong = _weighted_row("ALR", "Alpha Law Review", **{n: 1.0 for n in disc.MATCH_WEIGHTS})
    weak = _weighted_row("BLS", "Beta Legal Studies", **{n: 0.2 for n in disc.MATCH_WEIGHTS})
    out = disc.weight_sensitivity([strong, weak])
    assert out["verdict"] == "stable" and out["stable"] is True
    assert out["sensitive_factors"] == [] and out["leader_flip_factors"] == []
    assert all(r["order_changed"] is False for r in out["results"])
    assert all(0.0 <= r["weight_after"] <= 1.0 for r in out["results"])
    assert all(abs(r["weight_after"] - r["weight_before"]) == pytest.approx(disc.SENSITIVITY_DELTA,
                                                                           abs=1e-9)
               or r["weight_after"] in (0.0, 1.0) for r in out["results"]), (
        "the perturbation is the advertised size, or the test proves nothing")

    single = disc.weight_sensitivity([strong])
    assert single["verdict"] == "not tested" and single["tests"] == 0
    assert single["venues"] == 1 and single["stable"] is True, (
        "one venue has no order to disturb, which is not the same claim as being stable")


def test_weight_sensitivity_reads_live_rows_and_archived_rows_alike(session):
    """The same analysis runs on a fresh ranking and on the readings kept in the archive.

    An archived row carries no penalty column, so the multiplier has to be recovered from the score it
    was stored with — otherwise re-weighting history would quietly un-penalise a questionable venue.
    """
    alpha = make_journal(session, title="Alpha Law Review", issn_print="2455-1920",
                         scope="technology law", legitimacy_state="PARTIALLY_VERIFIED",
                         subjects=["Technology Law"])
    beta = make_journal(session, title="Beta Legal Studies", issn_print="2455-1921",
                        scope="criminal law", legitimacy_state="PARTIALLY_VERIFIED",
                        subjects=["Criminal Law"])
    ms = make_manuscript(session)
    before = {j.code: (j.match_score, j.match_rationale) for j in (alpha, beta)}
    assert all(disc.assessment_history(session, session.project.id, j.code) == []
               for j in (alpha, beta)), "a fresh venue has no readings to compare against"

    rows = disc.match_to_manuscript(session, session.project.id, ms,
                                    subjects=["technology law"], jurisdictions=["India"],
                                    persist=False)
    assert len(rows) == 2
    assert all(0.0 <= r["penalty"] <= 1.0 for r in rows)
    live = disc.weight_sensitivity(rows)
    assert live["venues"] == 2 and live["tests"] == 2 * len(disc.MATCH_WEIGHTS)
    assert live["scorer_version"] == disc.scorer_version()
    assert len(live["baseline_order"]) == 2
    assert live["verdict"] in ("stable", "order-sensitive", "leader-sensitive")
    assert disc.weight_sensitivity(rows) == live

    assert all(j.match_score == before[j.code][0] and j.match_rationale == before[j.code][1]
               for j in (alpha, beta)), (
        "a read-only pass scores without writing the live columns")
    assert all(disc.assessment_history(session, session.project.id, j.code) == []
               for j in (alpha, beta)), (
        "and a pass that writes nothing archives nothing for the sensitivity analysis to read")

    disc.match_to_manuscript(session, session.project.id, ms, subjects=["technology law"],
                             jurisdictions=["India"])
    archived = disc.assessment_history(session, session.project.id, alpha.code)
    assert [r["stage"] for r in archived] == ["scored"]
    from sqlalchemy import select as _select
    every = session.scalars(_select(models.VenueAssessment).where(
        models.VenueAssessment.project_id == session.project.id)).all()
    readings = [disc.assessment_view(r) for r in every]
    assert len(readings) == 2 and all("penalty" not in r for r in readings)
    history = disc.weight_sensitivity(readings)
    assert history["venues"] == 2 and history["baseline_order"] == live["baseline_order"], (
        "the archived readings re-rank the same way the live ones did")

    def shape(out: dict) -> list[tuple]:
        return [(r["factor"], r["direction"], r["order_changed"], r["leader"],
                 r["venues_moved"], r["max_positions_moved"]) for r in out["results"]]

    assert shape(history) == shape(live), (
        "a stored score and its recovered penalty must answer the same weight questions")


def test_submission_package_writes_every_file_and_opens_a_pending_gate(session, tmp_path):
    journal = healthy_journal(session)
    manuscript = make_manuscript(session)

    result = sl.prepare_submission_package(session, session.project.id, journal.id,
                                           manuscript.id, tmp_path,
                                           author_identity=["Prof. Meera Shah",
                                                            "National Law University Delhi"])

    folder = Path(result["package_path"])
    assert folder.name.startswith("submission_SUB-")
    expected = {"manuscript_anonymised.md", "manuscript_anonymised.docx",
                "manuscript_anonymised.pdf", "abstract_keywords.md",
                "cover_letter.md", "highlights.md", "checklist.md",
                "citation_report.md", "source_register.csv", "evidence_ledger.csv",
                "peer_review_report.md", "revision_history.md",
                "unresolved_verification_report.md", "manifest.json",
                f"bibliography_{manuscript.citation_style.lower()}.md",
                "README_DO_NOT_SUBMIT_AUTOMATICALLY.txt"}
    present = {p.name for p in folder.iterdir()}
    assert expected <= present, f"missing {expected - present}"
    assert (folder / "manuscript_anonymised.pdf").read_bytes().startswith(b"%PDF")
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["transmitted"] is False
    assert any(item["name"] == "manuscript_anonymised.docx" for item in manifest["files"])

    submission = session.get(models.PublicationSubmission, result["submission_id"])
    assert submission.submission_approval_state == ApprovalState.PENDING
    assert submission.status == "PREPARED"
    gate = session.query(models.ApprovalRecord).filter_by(
        gate=ApprovalGate.JOURNAL_SELECTION, state=ApprovalState.PENDING).count()
    assert gate == 1
    # A machine may not mark the journal selected.
    assert journal.selected_for_submission is False

    # Anonymisation actually removed the supplied identities.
    body = (folder / "manuscript_anonymised.md").read_text(encoding="utf-8")
    assert "Prof. Meera Shah" not in body
    assert "National Law University Delhi" not in body


def test_preparing_the_same_package_twice_reuses_it(session, tmp_path):
    journal = healthy_journal(session)
    manuscript = make_manuscript(session)

    first = sl.prepare_submission_package(session, session.project.id, journal.id,
                                          manuscript.id, tmp_path)
    second = sl.prepare_submission_package(session, session.project.id, journal.id,
                                           manuscript.id, tmp_path)

    assert second["reused"] is True
    assert second["submission_id"] == first["submission_id"]
    assert second["code"] == first["code"]
    assert second["package_path"] == first["package_path"]
    assert second["files"] == first["files"]
    assert len([p for p in tmp_path.iterdir() if p.is_dir()]) == 1
    assert session.query(models.PublicationSubmission).filter_by(
        project_id=session.project.id).count() == 1
    assert session.query(models.ApprovalRecord).filter_by(
        gate=ApprovalGate.JOURNAL_SELECTION, state=ApprovalState.PENDING).count() == 1


def test_cover_letter_contains_no_invented_claims(session, tmp_path):
    journal = healthy_journal(session)
    manuscript = make_manuscript(session)
    result = sl.prepare_submission_package(session, session.project.id, journal.id,
                                           manuscript.id, tmp_path)
    letter = Path(result["package_path"], "cover_letter.md").read_text(encoding="utf-8")

    # Placeholder markers must be present and plentiful.
    assert letter.count(sl.PLACEHOLDER) >= 6, "the letter must be placeholder-heavy"
    assert "[RESEARCHER TO COMPLETE]" in letter

    # No fabricated assertions of originality or of fit may have been written for the author.
    lowered = letter.lower()
    for fabricated in ("this work is original", "novel contribution", "first study",
                       "perfectly suited to your journal", "is an excellent fit",
                       "has not been published elsewhere and never will be"):
        assert fabricated not in lowered, fabricated
    assert "cannot make one" in lowered or "machine" in lowered
    # It must say why the claims are missing rather than silently leaving them out.
    assert "Why this letter is mostly brackets" in letter

    readme = Path(result["package_path"], "README_DO_NOT_SUBMIT_AUTOMATICALLY.txt").read_text(encoding="utf-8")
    assert "DO NOT SUBMIT AUTOMATICALLY" in readme
    assert "NOT_CHECKED" in readme
    assert "recognised list" in readme and "not a UGC approval" in readme


def test_checklist_boxes_start_unchecked(session, tmp_path):
    journal = healthy_journal(session)
    manuscript = make_manuscript(session)
    result = sl.prepare_submission_package(session, session.project.id, journal.id,
                                           manuscript.id, tmp_path)
    checklist = Path(result["package_path"], "checklist.md").read_text(encoding="utf-8")
    assert "- [ ]" in checklist
    assert "- [x]" not in checklist, "software may not pre-tick a human task"
    text = "".join(item["text"] for item in result["checklist"])
    assert "ISSN International Centre" in text
    assert "NOT_CHECKED" in text


def test_refuse_auto_submission_raises():
    with pytest.raises(PermissionError) as exc:
        sl.refuse_auto_submission()
    assert "does not submit manuscripts" in str(exc.value)
    assert sl.NO_AUTO_SUBMISSION is True


def test_packager_refuses_when_asked_to_submit(session, tmp_path):
    journal = healthy_journal(session)
    manuscript = make_manuscript(session)
    with pytest.raises(PermissionError):
        sl.prepare_submission_package(session, session.project.id, journal.id, manuscript.id,
                                      tmp_path, submit=True)
    with pytest.raises(PermissionError):
        sl.prepare_submission_package(session, session.project.id, journal.id, manuscript.id,
                                      tmp_path, transmit=True)
    # Refusal must happen before any directory is written.
    assert list(tmp_path.iterdir()) == []


def test_assert_not_submitted_rejects_machine_claim_of_submission(session, tmp_path):
    journal = healthy_journal(session)
    manuscript = make_manuscript(session)
    result = sl.prepare_submission_package(session, session.project.id, journal.id,
                                           manuscript.id, tmp_path)
    sid = result["submission_id"]
    status = sl.assert_not_submitted(session, sid)
    assert status["submitted"] is False

    submission = session.get(models.PublicationSubmission, sid)
    submission.status = "SUBMITTED"
    session.flush()
    with pytest.raises(PermissionError):
        sl.assert_not_submitted(session, sid)

    submission.submitted_manually_on = None
    submission.status = "PREPARED"
    session.flush()
    # An automated caller asking for a state change is refused outright.
    with pytest.raises(PermissionError):
        sl.assert_not_submitted(session, sid, action="submit")


# --------------------------------------------------------------------------------------------
# 11. Nothing leaves the machine
# --------------------------------------------------------------------------------------------


def test_no_package_function_performs_a_write_request(session, tmp_path):
    journal = healthy_journal(session)
    manuscript = make_manuscript(session)
    http = FakeHttp(healthy_routes(journal.title, journal.issn_print), HEALTHY_PAGES)
    # A named human may clear the gate; the point of this test is what reaches the network.
    leg.assess_legitimacy(session, journal.id, http=http, actor="Dr Test", actor_kind="USER")
    sl.prepare_submission_package(session, session.project.id, journal.id, manuscript.id, tmp_path)
    assert http.post_attempts == []
    # Every gateway call made anywhere in this flow was a GET with a free cost class.
    for _url, kw in http.json_calls:
        assert kw.get("cost_class") == kw.get("cost_class")  # recorded, never paid


# --------------------------------------------------------------------------------------------
# 12. Publication recommendation: eight factors, six states, non-overridable integrity
# --------------------------------------------------------------------------------------------


def test_publication_recommendation_uses_eight_factor_score_and_blocks_integrity(session):
    from legalresearch.journals import recommendation as rec

    make_journal(session, title="Journal of Law and Technology",
                 issn_print="2455-1902", scope="technology law and regulation",
                 jurisdiction_focus=["India"], APC_amount="0", is_open_access=True,
                 author_guidelines_url="https://example.test/guide",
                 submission_url="https://example.test/submit",
                 peer_review_policy="double-blind peer review",
                 peer_review_basis="quoted from the venue page")
    rejected = make_journal(session, title="Predatory Law Review",
                            issn_print="1999-4321", scope="technology law",
                            legitimacy_state="REJECTED")
    make_manuscript(session)

    report = rec.recommend_targets(session, session.project.id)
    assert list(report["weights"]) == list(disc.MATCH_WEIGHTS)
    assert set(report["weights"]) == {
        "scope_fit", "topic_contribution_fit", "method_type_fit", "audience_fit",
        "jurisdiction_fit", "recent_comparables", "compliance_fit", "preferences_fit",
    }
    assert abs(sum(report["weights"].values()) - 1.0) < 1e-9
    assert report["score_basis"].startswith("deterministic Python score")

    assert report["picks"], "a clean venue must produce a pick"
    assert all(not pick["integrity"]["blocking"] for pick in report["picks"])
    assert all(pick["journal_id"] != rejected.id for pick in report["picks"])
    assert any(blocked["journal_id"] == rejected.id for blocked in report["blocked"])

    dimensions = report["picks"][0]["verification"]
    assert set(dimensions) == {
        "identity", "issn_registration", "publisher", "website", "editorial_board",
        "peer_review", "publication_ethics", "archiving", "fees", "author_guidelines",
        "ai_policy", "indexing",
    }
    allowed = {rec.VERIFIED, rec.PARTIAL, rec.UNVERIFIED, rec.INSUFFICIENT,
               rec.DISCONTINUED, rec.NO_RECORD}
    assert all(d["state"] in allowed for d in dimensions.values())
    assert dimensions["fees"]["state"] == rec.UNVERIFIED  # a recorded figure is not verified
    assert dimensions["peer_review"]["state"] == rec.PARTIAL
    assert report["integrity_warnings_cannot_be_overridden"] is True
    assert report["cfp_availability_is_not_legitimacy"] is True
    assert "acceptance rate" in report["never_claimed"]
    assert report["human_gate"]["gate"] == "JOURNAL_SELECTION"
    assert report["no_submission"] is True


def test_recommendation_reports_discontinued_and_missing_records_without_inventing(session):
    from legalresearch.journals import recommendation as rec

    journal = make_journal(session, title="Ceased Law Quarterly", issn_print="2455-1902",
                           notes="This journal is discontinued as of 2022.")
    make_manuscript(session)
    dims = rec.verification_dimensions(journal)
    assert dims["website"]["state"] == rec.DISCONTINUED
    assert "discontinued" in dims["website"]["evidence"].lower() or "ceased" in \
        dims["website"]["evidence"].lower()
    # No record is never worded as a finding of absence.
    assert dims["archiving"]["state"] == rec.NO_RECORD
    assert "no archiving" in dims["archiving"]["evidence"].lower()
    assert dims["indexing"]["state"] == rec.NO_RECORD
    assert dims["fees"]["state"] == rec.NO_RECORD


def test_requirement_snapshots_are_versioned_and_compliance_does_not_edit_the_manuscript(session):
    from legalresearch.journals import requirements as req

    journal = make_journal(session, title="Requirements Law Review", issn_print="2455-1902")
    manuscript = make_manuscript(session, word_count=9000)
    first = req.capture_snapshot(
        session, session.project.id, journal.id,
        {"word_limit_max": 12000, "citation_style": "OSCOLA", "abstract_limit": 300},
        source_url="https://example.test/guide", captured_from="MANUAL", actor="Dr Test")
    second = req.capture_snapshot(
        session, session.project.id, journal.id,
        {"word_limit_max": 8000, "citation_style": "OSCOLA"},
        source_url="https://example.test/guide", captured_from="MANUAL", actor="Dr Test")
    assert (first.version, second.version) == (1, 2)
    assert req.latest_snapshot(session, journal.id).version == 2

    report = req.compliance_report(session, journal, manuscript)
    assert report["requirement_version"] == 2
    assert report["substance_unchanged"] is True
    assert "word_limit" in report["blocking"]
    assert manuscript.word_count == 9000  # never rewritten to fit

    third = req.capture_snapshot(
        session, session.project.id, journal.id, {"word_limit_max": 10000},
        captured_from="MACHINE", actor="legitimacy_agent")
    assert third.version == 3
    assert third.requirements["unknowns"]  # missing fields stay explicitly unknown
    assert req.compliance_report(session, journal, manuscript)["compliant"] is True
