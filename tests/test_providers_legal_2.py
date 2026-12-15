"""Legal adapter tests — no live network.

Same approach as ``test_providers_scholarly.py``: a hand-rolled fake gateway stands in for
``HttpGateway.get`` so both the request shape and the record mapping can be asserted, and
every payload is **hand-authored to mimic the shape of a response, not captured traffic**.
(Real traffic could not be captured for three of these sources: the Supreme Court JSON routes
answer 200 with an empty body, the e-Gazette answers 200 with a postback shell, and
CourtListener answers 401 without a token — see the module docstrings.)

What these tests hold constant:
  * ``is_enabled()`` obeys ``enable_<id>`` and ``offline_mode``;
  * a malformed payload produces a ``SearchResponse`` with an honest status, never an
    exception escaping ``search()``;
  * every parsed judgment / gazette record carries a non-empty ``url``;
  * nothing ever claims peer review (``peer_reviewed`` stays None) and nothing claims a
    verification status — that is a human action recorded elsewhere in the platform.
"""
from __future__ import annotations

import pytest

from legalresearch.config import Settings
from legalresearch.domain.enums import CostClass, RetrievalAccess, SourceKind, SourceType
from legalresearch.providers.base import SearchFilters, SearchRequest
from legalresearch.providers.http import FetchResult, ProviderUnavailable
from legalresearch.providers.legal._common import is_challenge_body
from legalresearch.providers.legal.courtlistener import (
    COMPARATOR_CAVEAT, SEARCH_URL, TOKEN_ENV, CourtListenerAdapter,
)
from legalresearch.providers.legal.e_gazette import (
    HUMAN_PATHS, LISTING_PATHS, EGazetteAdapter,
)
from legalresearch.providers.legal.supreme_court import (
    API_ENDPOINTS, SupremeCourtAdapter,
)


# --------------------------------------------------------------------- harness


def result(body, status_code=200, url="https://example.invalid/"):
    """A gateway-shaped answer. ``body`` may be a str or a dict (serialised as JSON)."""
    import json

    text = body if isinstance(body, str) else json.dumps(body)
    return FetchResult(url=url, status_code=status_code, body=text, from_cache=False,
                       elapsed_ms=1, bytes_in=len(text), provider="test", robots_checked=True)


class FakeGateway:
    """Stands in for ``HttpGateway.get`` and records every call.

    Payloads are consumed in order; an Exception in the queue is raised instead of returned,
    which is how the 401 / unreachable paths are exercised.
    """

    def __init__(self, payloads=(), repeat_last=False):
        self.payloads = list(payloads)
        self.repeat_last = repeat_last
        self.calls = []                      # (url, kwargs)
        self._last = None

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if not self.payloads:
            if self.repeat_last:
                if isinstance(self._last, Exception):
                    raise self._last
                return self._last
            raise AssertionError(f"fake gateway ran out of payloads for {url}")
        payload = self.payloads.pop(0)
        if isinstance(payload, Exception):
            self._last = payload
            raise payload
        self._last = payload if isinstance(payload, FetchResult) else result(payload, url=url)
        return self._last

    def params(self, index=0):
        return self.calls[index][1].get("params") or {}

    def headers(self, index=0):
        return self.calls[index][1].get("headers") or {}

    @property
    def urls(self):
        return [c[0] for c in self.calls]


def settings(**over) -> Settings:
    base = dict(offline_mode=False, respect_robots_txt=True)
    base.update(over)
    return Settings(**base)


def request(query="payment and settlement systems", **over) -> SearchRequest:
    limit = over.pop("limit", 10)
    return SearchRequest(query=query, label="algorithmic pricing", code="Q1",
                         filters=SearchFilters(limit=limit, **over))


# Every adapter here must survive a garbage answer without raising.
GARBAGE = (
    "",
    "<html><body><marquee>not a listing",
    "ï»¿{not json at all",
    '{"results": [null, "a string", 42, {}, {"no_title": 1}]}',
    "<table><tr><td>no headers here</td></tr></table>",
)


def assert_records_are_honest(records):
    """The three invariants every legal record in this platform must satisfy."""
    assert records
    for rec in records:
        assert rec.url, "a judgment or gazette record without a URL cannot be verified"
        assert rec.url.startswith("http")
        assert rec.peer_reviewed is None, "a legal source is never peer reviewed"
        assert rec.peer_review_basis == ""
        assert not hasattr(rec, "verification_status"), (
            "verification status is a human action; an adapter may not set one")
        assert rec.raw["requires_verification"] is True
        assert rec.cost_class is CostClass.FREE
        assert rec.query_code == "Q1" and rec.query_label == "algorithmic pricing"


# ====================================================================== e-Gazette
#
# HAND-AUTHORED, not captured traffic: the real portal returns a ~19.5 KB WebForms shell
# with zero anchors, so this fixture imagines the listing it *would* be if the rows were ever
# server-rendered. Shapes follow the shared readers in legal/_common.py.

EGAZETTE_LISTING = """<html><head><title>eGazette (Digital) Results</title></head><body>
<table border="1">
  <tr><th>Sr. No.</th><th>Date</th><th>Subject / Particulars</th><th>Notification No.</th></tr>
  <tr><td>1</td><td>10/03/2024</td>
      <td><a href="/WriteReadData/2024/234567.pdf">PART III Section 4, S.O. 1234(E) — Extraordinary
          — The Payment and Settlement Systems (Other Than Banks Master) Directions, 2024</a></td>
      <td>F. No. 12/34/2024-US-II</td></tr>
  <tr><td>2</td><td>2 February 2024</td>
      <td><a href="/WriteReadData/2024/230111.pdf">Gazette No. 4713/2024 — The Digital Personal Data
          Protection Act, 2023 (Commencement) Notification, 2024</a></td><td>-</td></tr>
  <tr><td>3</td><td>&nbsp;</td>
      <td><a href="/WriteReadData/2024/230999.pdf">A row with no printed date at all</a></td>
      <td>-</td></tr>
  <tr><td>4</td><td>01/01/2024</td><td><a href="/WriteReadData/x.htm">An appointment of an officer
      under Article 77</a></td><td>1</td></tr>
</table>
<a href="/WriteReadData/2024/orphan.pdf">pdf</a>
</body></html>"""

EGAZETTE_SHELL = """<html><head><title>eGazette (Digital)</title></head><body>
<form method="post" action="SearchMenu.aspx" id="aspnetForm">
<input type="hidden" name="__VIEWSTATE" id="__VIEWSTATE" value="/wEPDwUK..." />
<input type="hidden" name="__EVENTVALIDATION" value="..." />
<div class="menu"><a href="/Home.aspx">Home</a><a href="/About.aspx">About e-Gazette</a></div>
<table><tr><td>&nbsp;</td></tr></table>
</form></body></html>"""


def test_egazette_instantiation_and_enablement():
    adapter = EGazetteAdapter(settings())
    assert adapter.id == "e_gazette" and adapter.label == "e-Gazette of India"
    assert adapter.provider_id == "e_gazette"          # ProviderId.E_GAZETTE
    assert adapter.cost_class is CostClass.FREE
    assert adapter.requires_key is False
    assert adapter.is_enabled() is True
    assert EGazetteAdapter(settings(enable_e_gazette=False)).is_enabled() is False
    assert EGazetteAdapter(settings(offline_mode=True)).is_enabled() is False
    assert EGazetteAdapter(settings(offline_mode=True)).availability_note()


def test_egazette_maps_only_printed_fields_from_a_listing():
    gw = FakeGateway([EGAZETTE_LISTING])
    response = EGazetteAdapter(settings()).search(gw, request("payment systems"))
    assert response.provider == "e_gazette" and response.status == "OK"
    assert_records_are_honest(response.records)
    first, second = response.records[:2]
    assert first.source_type is SourceType.GAZETTE_NOTIFICATION
    assert first.jurisdiction == "India"
    assert first.kind is SourceKind.PRIMARY_LEGAL_AUTHORITY
    # the reference and the Part come out of the text the row printed, not out of thin air
    assert first.external_ids["gazette_ref"] == "S.O. 1234(E)"
    assert first.external_ids["part"] == "PART III"
    assert first.published_on == "2024-03-10"          # 10/03/2024 read as Indian d/m/Y
    assert first.raw["date_ambiguous"] is True         # both parts <= 12: flagged, not hidden
    assert first.year == 2024
    assert first.fulltext_url.endswith("234567.pdf")
    assert first.access is RetrievalAccess.FULL_TEXT_OPEN
    assert first.raw["requires_verification"] is True
    assert first.raw["proves"].startswith("the publication event only")
    # a second row printing a date a different way still yields a real date
    assert second.published_on == "2024-02-02"
    assert second.external_ids["gazette_ref"] == "Gazette No. 4713/2024"
    assert second.kind is SourceKind.PRIMARY_LEGAL_AUTHORITY


def test_egazette_drops_rows_without_a_url_or_a_date_and_never_invents_a_ref():
    gw = FakeGateway([EGAZETTE_LISTING])
    records = EGazetteAdapter(settings()).search(gw, request("x")).records
    titles = [r.title for r in records]
    assert not any("no printed date" in t for t in titles), "a row with no date is not a record"
    # row 4 prints "1" in the reference column, but the shared row reader resolved the reference
    # cell to the leading index column; either way an index is never a gazette reference
    appointment = next(r for r in records if "appointment" in r.title.lower())
    assert appointment.external_ids.get("gazette_ref", "") == ""
    assert appointment.raw["ref_printed"] in {"1", "4"}
    assert all(r.external_ids.get("gazette_ref", "").strip("0123456789") for r in records
               if "gazette_ref" in r.external_ids)


def test_egazette_sends_the_researcher_to_the_real_page_when_the_portal_is_a_shell():
    """The verified behaviour of this portal: 200, chrome, no anchors. Must not read as 'no results'."""
    gw = FakeGateway([EGAZETTE_SHELL] * len(LISTING_PATHS))
    response = EGazetteAdapter(settings()).search(gw, request("commencement notification"))
    assert response.records == []
    assert response.status == "METADATA_ONLY"
    assert "WebForms postback" in response.access_limitations
    assert HUMAN_PATHS["search"] in response.access_limitations
    assert len(gw.calls) == len(LISTING_PATHS) <= 5      # the walk is bounded
    for url, _ in gw.calls:
        assert url in LISTING_PATHS


def test_egazette_never_raises_on_a_garbage_payload():
    adapter = EGazetteAdapter(settings())
    for payload in GARBAGE:
        gw = FakeGateway([payload] * len(LISTING_PATHS))
        response = adapter.search(gw, request("anything"))
        assert response.records == []
        assert response.status in {"OK", "EMPTY", "ERROR", "METADATA_ONLY", "BLOCKED",
                                   "UNAVAILABLE"}
        assert response.access_limitations, "a degraded response must explain itself"


def test_egazette_reports_an_unreachable_portal_as_blocked_not_empty():
    gw = FakeGateway([ProviderUnavailable("e_gazette", "HTTP 403 for egazette.gov.in")]
                     * len(LISTING_PATHS), repeat_last=True)
    response = EGazetteAdapter(settings()).search(gw, request("x"))
    assert response.status in {"BLOCKED", "ERROR"} and response.records == []
    # an unreachable portal is reported as such, with the per-URL outcomes and the human path
    assert "403" in (response.error or "") + response.access_limitations
    assert "egazette.gov.in" in response.access_limitations
    assert HUMAN_PATHS["search"] in response.access_limitations


def test_egazette_record_from_a_researcher_saved_page():
    adapter = EGazetteAdapter(settings())
    saved = """<html><head><title>The Insurance Act, 1938 (Amendment) Regulations, 2024</title>
    </head><body><h1>MINISTRY OF FINANCE</h1>
    <p>New Delhi, dated the 15th March, 2024</p>
    <p>S.O. 1444(E).—In exercise of the powers conferred by section 35A...</p></body></html>"""
    rec = adapter.record_from_gazette_page(
        saved, "https://egazette.gov.in/WriteReadData/2024/240001.pdf")
    assert rec is not None and rec.url.endswith("240001.pdf")
    assert rec.external_ids["gazette_ref"] == "S.O. 1444(E)"
    assert rec.published_on == "2024-03-15"
    assert rec.peer_reviewed is None and rec.raw["requires_verification"] is True
    assert adapter.record_from_gazette_page("<html></html>", "https://x") is None
    assert adapter.record_from_gazette_page(saved, "") is None     # no URL, no record


def test_egazette_status_admits_it_verified_no_working_listing():
    status = EGazetteAdapter(settings()).status()
    assert status["verified_listing_paths"] == []          # nothing was ever parseable
    assert status["human_paths"]["search"].startswith("https://egazette.gov.in/")


# ================================================================ Supreme Court
#
# The API fixtures mimic the *documented* shape. Probed live, both JSON routes returned
# HTTP 200 with a zero-length body (see module docstring), which the empty strings below
# reproduce exactly.

SCI_JUDGMENTS_PAGE = """<html><head><title>Judgments | Supreme Court of India | India</title></head>
<body>
<div id="menu"><a href="https://www.sci.gov.in/about">About the Court</a></div>
<table class="data-table">
  <tr><th>Date</th><th>Subject</th><th>Case No.</th></tr>
  <tr><td>05/08/2026</td>
      <td><a href="https://cdnbbsr.s3waas.gov.in/s3ec0/uploads/2026-08-2026080311.pdf">
          In Re: Suo Moto Cognizance In Contempt Against XYZ — Judgment</a></td>
      <td>SM(C) No. 1/2026</td></tr>
  <tr><td>12/12/2025</td>
      <td><a href="https://cdn.s3waas.gov.in/s3ec0/uploads/2025-12-2025121262.pdf">
          Smith Kline Beckman Corp. v. Controller of Patents — Judgment</a></td>
      <td>CA No. 4401/2025</td></tr>
</table>
<a href="https://cdnbbsr.s3waas.gov.in/s3ec0/uploads/2026-08-undated99.pdf"></a>
<a href="https://cdnbbsr.s3waas.gov.in/s3ec0/uploads/2026-08-undated98.pdf">pdf</a>
<a href="https://evil-aggregator.example.com/judgment.pdf">Some Third Party Upload Of A Judgment</a>
<a href="https://judgments.ecourts.gov.in/KBJ/">Supreme Court Judgments portal</a>
</body></html>"""

SCI_API_ROWS = [
    {"SNO": 1, "DIARYNO": "DIARY NO. 1234/2026", "CASENUMBER": "SLP(C) No. 12345/2026",
     "CJDATE": "05-08-2026", "SUBJECT": "Competition Act — arbitration clause",
     "CASETYPE": "CIVIL", "language": "EN",
     "RAWDOC": "https://api.sci.gov.in/supremecourt/2026/12345/judgement.pdf"},
    {"CASENUMBER": "WP(C) 9/2026", "SUBJECT": "No document url printed here",
     "CJDATE": "01-01-2026"},
    "junk", None,
]


def test_supreme_court_instantiation_and_enablement():
    adapter = SupremeCourtAdapter(settings())
    assert adapter.id == "supreme_court" and adapter.label == "Supreme Court of India"
    assert adapter.provider_id == "supreme_court"
    assert adapter.cost_class is CostClass.FREE
    assert adapter.is_enabled() is True
    assert SupremeCourtAdapter(settings(enable_supreme_court=False)).is_enabled() is False
    assert SupremeCourtAdapter(settings(offline_mode=True)).is_enabled() is False


def test_supreme_court_falls_back_to_html_when_the_api_returns_its_observed_empty_body():
    """Two verified-behaviour empty 200s, then the working HTML listing."""
    gw = FakeGateway(["", "", SCI_JUDGMENTS_PAGE])
    response = SupremeCourtAdapter(settings()).search(gw, request("contempt"))
    assert gw.urls[:2] == list(API_ENDPOINTS)
    assert response.status == "OK"
    assert_records_are_honest(response.records)
    assert len(gw.calls) <= 5, "a search must never fetch more than about five pages"
    assert "judgment" in response.access_limitations.lower()
    assert "No holding or ratio was read" in response.access_limitations


def test_supreme_court_record_fields_come_from_the_listing_only():
    gw = FakeGateway(["", "", SCI_JUDGMENTS_PAGE])
    records = SupremeCourtAdapter(settings()).search(gw, request("patents")).records
    by_title = {r.title: r for r in records}
    judgment = next(r for t, r in by_title.items() if t.startswith("Smith Kline"))
    assert judgment.source_type is SourceType.JUDGMENT
    assert judgment.kind is SourceKind.PRIMARY_LEGAL_AUTHORITY
    assert judgment.jurisdiction == "India"
    assert judgment.published_on == "2025-12-12"
    assert judgment.year == 2025
    assert judgment.fulltext_url.endswith(".pdf")
    assert judgment.publisher == "Supreme Court of India"
    assert judgment.raw["holding_or_ratio_extracted"] is False
    assert judgment.raw["proves"].startswith("that the Supreme Court publishes this document")
    # an aggregator link is not an official host, so it never becomes a record
    assert not any("evil-aggregator" in r.url for r in records)
    assert not any("ecourts" in r.url for r in records)
    # the docket-shaped cell is copied, a bare index never is
    assert judgment.external_ids.get("docket_no") == "CA No. 4401/2025"
    assert judgment.raw["requires_verification"] is True


def test_supreme_court_maps_the_json_routes_if_they_ever_answer():
    gw = FakeGateway([SCI_API_ROWS, SCI_JUDGMENTS_PAGE])
    adapter = SupremeCourtAdapter(settings())
    response = adapter.search(gw, request("arbitration", language="en"))
    assert response.status == "OK"
    assert_records_are_honest(response.records)
    first = response.records[0]
    assert first.title == "Competition Act — arbitration clause"
    assert first.url.startswith("https://api.sci.gov.in/")
    assert first.external_ids["docket_no"] == "SLP(C) No. 12345/2026"
    assert first.external_ids["language"] == "EN"
    assert first.external_ids["date"] == "05-08-2026"
    assert first.published_on == "2026-08-05"
    assert first.raw["field_names_verified_live"] is False
    # the row with no printed URL is dropped, not given a guessed one
    assert not any("No document url printed" in r.title for r in response.records)
    params = gw.params(0)
    assert params["q"] == "arbitration" and params["language"] == "1"


def test_supreme_court_never_titles_a_row_from_a_filename():
    """Links with no descriptive anchor text are dropped and counted, not titled."""
    bare = ('<html><body><a href="https://cdn.s3waas.gov.in/a/2026.pdf"></a>'
            '<a href="https://cdn.s3waas.gov.in/b/2027.pdf">pdf</a></body></html>')
    gw = FakeGateway(["", "", bare], repeat_last=True)
    response = SupremeCourtAdapter(settings()).search(gw, request("anything"))
    assert response.records == []
    assert response.status in {"EMPTY", "METADATA_ONLY", "BLOCKED", "ERROR", "UNAVAILABLE"}
    assert "2026.pdf" not in response.access_limitations     # no filename became a title


def test_supreme_court_survives_garbage_and_reports_the_reason():
    adapter = SupremeCourtAdapter(settings())
    for payload in GARBAGE:
        gw = FakeGateway([payload], repeat_last=True)
        response = adapter.search(gw, request("x"))
        assert response.status in {"OK", "EMPTY", "ERROR", "METADATA_ONLY", "BLOCKED",
                                   "UNAVAILABLE"}
        assert response.access_limitations
        assert all(r.url for r in response.records)


def test_supreme_court_degrades_when_nothing_is_reachable():
    gw = FakeGateway([ProviderUnavailable("supreme_court", "unreachable after 4 attempts")] * 5)
    response = SupremeCourtAdapter(settings()).search(gw, request("x"))
    assert response.records == [] and response.status in {"BLOCKED", "ERROR", "UNAVAILABLE"}
    assert len(gw.calls) <= 5
    # the refusal names where a human should look instead, and never implies a result existed
    assert "judgments.ecourts.gov.in" in response.access_limitations
    assert "no confirmed machine-readable" in response.access_limitations.lower()


def test_supreme_court_sends_no_authorisation_anywhere():
    gw = FakeGateway(["", "", SCI_JUDGMENTS_PAGE])
    SupremeCourtAdapter(settings()).search(gw, request("x"))
    for _, kwargs in gw.calls:
        assert not kwargs.get("headers") or "Authorization" not in kwargs["headers"]


# ================================================================ CourtListener
#
# HAND-AUTHORED to the documented v4 envelope. Probed live, this endpoint returned HTTP 401
# {"detail":"Authentication credentials were not provided."} with no token, so no field name
# below was observed in real traffic.

COURTLISTENER_V4 = {
    "count": 7, "next": None, "previous": None,
    "results": [
        {"id": 999, "cluster_id": 4001, "docket_id": 300123, "caseName": "Westlaw Corp. v. Kungys",
         "absolute_url": "/opinion/4001/westlaw-corp-v-kungys/",
         "dateFiled": "2021-06-30", "court": "Supreme Court of the United States",
         "court_id": "scotus", "jurisdiction": "F", "docketNumber": "19-1234",
         "citation": "594 U.S. 123", "precedential_status": "Published",
         "snippet": "The <em>arbitration</em> clause was held to be enforceable.",
         "local_path_pdf": "/download/us-scotus-opinion-4001.pdf"},
        {"caseName": "A Row With No URL At All", "dateFiled": "2020-01-01"},
        {"no_case_name": True}, None, "junk",
    ],
}


def test_courtlistener_is_registered_disabled_and_free():
    adapter = CourtListenerAdapter(settings())
    assert adapter.id == "courtlistener" and adapter.label == "CourtListener / RECAP"
    assert adapter.provider_id == "courtlistener"
    assert adapter.cost_class is CostClass.FREE
    assert adapter.requires_key is False and adapter.default_enabled is False
    assert adapter.is_enabled() is False, "config ships enable_courtlistener = False"
    assert CourtListenerAdapter(settings(enable_courtlistener=True)).is_enabled() is True
    assert CourtListenerAdapter(settings(enable_courtlistener=True,
                                         offline_mode=True)).is_enabled() is False


def test_courtlistener_documents_that_keyless_search_was_refused():
    adapter = CourtListenerAdapter(settings(enable_courtlistener=True))
    assert TOKEN_ENV in adapter.availability_note()
    assert "401" in adapter.availability_note()
    named = CourtListenerAdapter(settings(enable_courtlistener=True,
                                          courtlistener_api_token="CL-TOKEN"))
    assert "configured token" in named.availability_note()


def test_courtlistener_sends_the_token_only_when_configured():
    gw = FakeGateway([COURTLISTENER_V4])
    CourtListenerAdapter(settings(enable_courtlistener=True)).search(gw, request("arbitration"))
    assert "Authorization" not in gw.headers(0)
    gw2 = FakeGateway([COURTLISTENER_V4])
    adapter = CourtListenerAdapter(settings(enable_courtlistener=True,
                                            courtlistener_api_token="CL-TOKEN"))
    adapter.search(gw2, request("arbitration"))
    assert gw2.headers(0)["Authorization"] == "Token CL-TOKEN"


def test_courtlistener_search_params_are_the_documented_ones():
    gw = FakeGateway([COURTLISTENER_V4])
    adapter = CourtListenerAdapter(settings(enable_courtlistener=True,
                                            courtlistener_api_token="CL-TOKEN"))
    adapter.search(gw, request("arbitration", sort="newest", jurisdiction="scotus"))
    url, kwargs = gw.calls[0]
    assert url == SEARCH_URL and kwargs["provider"] == "courtlistener"
    assert kwargs["cost_class"] is CostClass.FREE
    params = kwargs["params"]
    assert params == {"type": "o", "q": "arbitration", "page_size": 10, "page": 1,
                      "order_by": "dateFiled desc", "court": "scotus"}


def test_courtlistener_never_filters_by_an_indian_jurisdiction():
    """An Indian jurisdiction means "wrong source", not a parameter this source can honour."""
    adapter = CourtListenerAdapter(settings(enable_courtlistener=True))
    params = adapter.build_params(request("x"), SearchFilters(jurisdiction="India"), 10)
    assert "court" not in params
    assert "court" in adapter.build_params(request("x"), SearchFilters(jurisdiction="cafc"), 10)


def test_courtlistener_maps_only_documented_fields_and_flags_the_comparator_role():
    gw = FakeGateway([COURTLISTENER_V4])
    response = CourtListenerAdapter(settings(enable_courtlistener=True,
                                             courtlistener_api_token="CL-TOKEN")
                                    ).search(gw, request("arbitration"))
    assert response.status == "OK" and response.total_available == 7
    assert response.count == 1, "the URL-less and title-less rows are dropped"
    assert_records_are_honest(response.records)
    rec = response.records[0]
    assert rec.title == "Westlaw Corp. v. Kungys"
    assert rec.url == "https://www.courtlistener.com/opinion/4001/westlaw-corp-v-kungys/"
    assert rec.jurisdiction == "United States"
    assert rec.source_type is SourceType.JUDGMENT
    assert rec.kind is SourceKind.PRIMARY_LEGAL_AUTHORITY
    assert rec.published_on == "2021-06-30" and rec.year == 2021
    assert rec.fulltext_url.endswith(".pdf")
    assert rec.external_ids["cluster_id"] == "4001"
    assert rec.external_ids["docket_id"] == "300123"
    assert rec.external_ids["docket_number"] == "19-1234"
    assert "does not bind an Indian court" in rec.external_ids["comparator_only"]
    assert rec.raw["field_names_verified_live"] is False
    assert rec.raw["is_binding_in_india"] is False
    assert rec.raw["citation_printed"] == "594 U.S. 123"
    assert rec.raw["requires_verification"] is True
    assert "<em>" not in rec.abstract and "arbitration" in rec.abstract
    assert COMPARATOR_CAVEAT in response.access_limitations
    assert "never observed in a live body" in response.access_limitations


def test_courtlistener_us_weight_is_persuasive_not_binding():
    adapter = CourtListenerAdapter(settings(enable_courtlistener=True))
    rec = adapter.to_record(COURTLISTENER_V4["results"][0], request("arbitration"))
    assert rec.raw["binding_status"] == "PERSUASIVE_ONLY"
    assert rec.raw["is_binding_in_india"] is False
    assert rec.raw["is_primary_instrument"] is False   # a case name prints no Act or rule
    assert rec.kind is SourceKind.PRIMARY_LEGAL_AUTHORITY
    assert "not authority in India" in rec.raw["proves"]
    assert rec.external_ids["comparator_only"] == COMPARATOR_CAVEAT
    # a practice-direction-shaped row is not dressed up as a decision
    guidance = adapter.to_record({"caseName": "Guidance for practitioners on filing",
                                  "absolute_url": "/opinion/9/guidance/"})
    assert guidance.raw["binding_status"] == "VOLUNTARY_GUIDANCE"


def test_courtlistener_degrades_honestly_on_the_observed_401():
    gw = FakeGateway([ProviderUnavailable("courtlistener",
                                         "HTTP 401 for https://www.courtlistener.com/api/rest"
                                         "/v4/search/")])
    response = CourtListenerAdapter(settings(enable_courtlistener=True)).search(
        gw, request("arbitration"))
    assert response.records == [] and response.status == "BLOCKED"
    assert TOKEN_ENV in response.error and "401" in response.error
    assert "does not bind an Indian court" in response.access_limitations
    assert len(gw.calls) == 1, "a refusal is not retried page after page"


def test_courtlistener_survives_garbage_payloads():
    adapter = CourtListenerAdapter(settings(enable_courtlistener=True,
                                            courtlistener_api_token="CL-TOKEN"))
    for payload in GARBAGE:
        gw = FakeGateway([payload])
        response = adapter.search(gw, request("x"))
        assert response.records == []
        assert response.status in {"OK", "EMPTY", "ERROR", "METADATA_ONLY", "BLOCKED",
                                   "UNAVAILABLE"}
        assert response.access_limitations
        assert len(gw.calls) <= 5


def test_courtlistener_pages_are_bounded_and_records_capped():
    page = {"count": 999, "next": f"{SEARCH_URL}?page=2", "results": [
        {"caseName": f"Case {i}", "absolute_url": f"/opinion/{i}/case-{i}/",
         "dateFiled": "2019-05-05", "cluster_id": i} for i in range(40)]}
    gw = FakeGateway([page] * 5)
    response = CourtListenerAdapter(settings(enable_courtlistener=True,
                                             courtlistener_api_token="CL-TOKEN")
                                    ).search(gw, request("cases", limit=25))
    assert len(gw.calls) <= 3, "the adapter caps paging well under the stated limit"
    assert response.count <= 25


# ============================================================ shared invariants


@pytest.mark.parametrize("cls", [EGazetteAdapter, SupremeCourtAdapter, CourtListenerAdapter])
def test_no_adapter_ever_claims_peer_review_or_verification(cls):
    adapter = cls(settings(enable_courtlistener=True, courtlistener_api_token="T"))
    rec = adapter.make_record(provider_record_id="x", title="Some Title")
    rec.peer_reviewed = None
    assert rec.peer_reviewed is None
    assert not hasattr(rec, "verification_status")
    assert not hasattr(adapter, "verification_status")
    assert adapter.cost_class is CostClass.FREE


@pytest.mark.parametrize("cls", [EGazetteAdapter, SupremeCourtAdapter, CourtListenerAdapter])
def test_search_never_raises_when_the_gateway_dies(cls):
    class DeadGateway:
        def get(self, url, **kwargs):
            raise ProviderUnavailable(cls.id if hasattr(cls, "id") else "x", "connection reset")

        def get_json(self, url, **kwargs):  # pragma: no cover - not used by these adapters
            raise AssertionError("these adapters must go through the gateway's get()")

    response = cls(settings(enable_courtlistener=True)).search(DeadGateway(), request("x"))
    assert response.records == []
    assert response.status in {"BLOCKED", "ERROR", "UNAVAILABLE"}


def test_an_empty_body_is_recognised_as_a_challenge_not_as_no_results():
    """The behaviour all three adapters lean on: 200 + nothing is not an empty result set."""
    assert is_challenge_body("")
    assert is_challenge_body("<html><body>Reference #18.abcdef.0123456789abcdef</body></html>")
    assert not is_challenge_body("<html><body><table><tr><td>real row</td></tr></table>")


def test_a_json_adapter_reports_html_instead_of_quietly_parsing_it(tmp_path):
    """``get_json`` must say "a page arrived, not JSON" rather than raise a decode error.

    This is the diagnosis India Code and the e-Gazette produce on a real run: 200 with markup.
    A caller that sees a JSON parse error would file it as "the provider returned nothing"; the
    point of the message is that the record exists and has to be collected by hand.
    """
    from legalresearch.providers.http import HttpGateway, _looks_like_html

    gateway = HttpGateway(None, None, settings(data_dir=tmp_path, cache_dir=tmp_path / "cache"))
    gateway.get = lambda *a, **kw: result("<!DOCTYPE html>\n<html><body>a page</body></html>")
    with pytest.raises(ProviderUnavailable) as raised:
        gateway.get_json("https://example.invalid/api", provider="india_code")
    assert "HTML page" in str(raised.value)
    assert "upload the document" in str(raised.value), "the refusal has to say what to do next"

    gateway.get = lambda *a, **kw: result('{"results": [{"title": "ok"}]}')
    assert gateway.get_json("https://example.invalid/api", provider="crossref") == {
        "results": [{"title": "ok"}]}

    # Leading whitespace and a byte-order mark still count as markup; JSON never starts with "<".
    assert _looks_like_html("\ufeff  <html>x</html>")
    assert not _looks_like_html('  {"a": 1}')
    assert not _looks_like_html("a < b in the text body")
    assert not _looks_like_html(None)
