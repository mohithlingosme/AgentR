"""Provider adapter tests — no live network. A hand-rolled fake gateway is used so
the exact request params and the response mapping can both be asserted, and so
payloads can be copied from the shape the real APIs return.
"""
from __future__ import annotations

import pytest

from legalresearch.config import Settings
from legalresearch.domain.enums import CostClass, RetrievalAccess, SourceKind, SourceType
from legalresearch.providers.arxiv import ArxivAdapter
from legalresearch.providers.base import SearchFilters, SearchRequest, merge_records
from legalresearch.providers.crossref import CrossrefAdapter, date_parts
from legalresearch.providers.doaj import PEER_REVIEW_BASIS, DoajAdapter
from legalresearch.providers.http import ProviderUnavailable
from legalresearch.providers.internet_archive import InternetArchiveAdapter, is_access_restricted
from legalresearch.providers.openalex import OpenAlexAdapter, abstract_from_inverted_index, short_id
from legalresearch.providers.registry import (
    all_adapters, enabled_adapters, get_adapter, provider_status,
)
from legalresearch.providers.semantic_scholar import SemanticScholarAdapter
from legalresearch.providers.ssrn import SsrnAdapter


# --------------------------------------------------------------------- harness


class FakeGateway:
    """Stands in for HttpGateway.get_json / get_bytes and records every call.

    Payload lists are consumed in order; an Exception in the list is raised instead
    of returned, which is how the 429/5xx paths are exercised.
    """

    def __init__(self, json_payloads=(), bytes_payloads=()):
        self.json_payloads = list(json_payloads)
        self.bytes_payloads = list(bytes_payloads)
        self.calls = []          # (kind, url, kwargs)
        self.stamps = []         # records_returned values the adapter reported

    def note_records(self, count: int) -> None:
        """Mirror of `HttpGateway.note_records`; the real one writes to an audit row."""
        self.stamps.append(int(count or 0))

    def _take(self, kind, url, kwargs, queue):
        self.calls.append((kind, url, kwargs))
        if not queue:
            raise AssertionError(f"fake gateway ran out of {kind} payloads for {url}")
        payload = queue.pop(0)
        if isinstance(payload, Exception):
            raise payload
        return payload

    def get_json(self, url, **kwargs):
        return self._take("json", url, kwargs, self.json_payloads)

    def get_bytes(self, url, **kwargs):
        return self._take("bytes", url, kwargs, self.bytes_payloads)

    # convenience views
    @property
    def json_calls(self):
        return [c for c in self.calls if c[0] == "json"]

    @property
    def bytes_calls(self):
        return [c for c in self.calls if c[0] == "bytes"]

    def params(self, index=0):
        return self.calls[index][2].get("params") or {}

    def headers(self, index=0):
        return self.calls[index][2].get("headers") or {}


def settings(**over) -> Settings:
    base = dict(researcher_email="scholar@example.org", offline_mode=False)
    base.update(over)
    return Settings(**base)


def request(query="", **filter_over) -> SearchRequest:
    limit = filter_over.pop("limit", 5)
    return SearchRequest(query=query, filters=SearchFilters(limit=limit, **filter_over))


# ======================================================================= OpenAlex

OPENALEX_FIXTURE = {
    "meta": {"count": 41229, "db_response_time_ms": 41, "page": 1, "per_page": 2},
    "results": [
        {
            "id": "https://openalex.org/W4226290119",
            "doi": "https://doi.org/10.48550/arxiv.2201.00345",
            "title": "Shared Bidding Algorithms and Competition: Evading Antitrust Enforcement",
            "display_name": "Shared Bidding Algorithms and Competition: Evading Antitrust Enforcement",
            "publication_year": 2022,
            "publication_date": "2022-01-01",
            "language": "en",
            "type": "preprint",
            "abstract_inverted_index": {
                "We": [0], "study": [1], "algorithmic": [2], "collusion": [3],
                "when": [4], "firms": [5, 9], "share": [6], "one": [7], "pricing": [8],
                "algorithm": [10], "and": [11], "show": [12], "that": [13],
                "it": [14], "can": [15], "sustain": [16], "supra-competitive": [17],
                "prices.": [18],
            },
            "authorships": [
                {"author_position": "first",
                 "author": {"id": "https://openalex.org/A5012899343",
                            "display_name": "Nicolas Eschenbaum", "orcid": None},
                 "institutions": []},
                {"author_position": "middle",
                 "author": {"id": "https://openalex.org/A5051644751",
                            "display_name": "Philipp Esenberger"}, "institutions": []},
            ],
            "primary_location": {
                "landing_page_url": "http://arxiv.org/abs/2201.00345",
                "pdf_url": None,
                "is_oa": False,
                "source": {"display_name": "arXiv", "type": "repository", "is_in_doaj": False},
            },
            "best_oa_location": {
                "landing_page_url": "http://arxiv.org/abs/2201.00345",
                "pdf_url": "https://arxiv.org/pdf/2201.00345",
                "is_oa": True,
                "source": {"display_name": "arXiv", "type": "repository"},
            },
            "open_access": {"is_oa": True, "oa_status": "green",
                            "oa_url": "https://arxiv.org/pdf/2201.00345",
                            "any_repository_has_fulltext": True},
            "cited_by_count": 21,
            "referenced_works_count": 20,
            "referenced_works": ["https://openalex.org/W2750605955", "https://openalex.org/W2741809827"],
            "related_works": ["https://openalex.org/W7167608505"],
            "ids": {"openalex": "https://openalex.org/W4226290119",
                    "arxiv": "https://arxiv.org/abs/2201.00345",
                    "doi": "https://doi.org/10.48550/arxiv.2201.00345"},
            "biblio": {"volume": "", "issue": "", "first_page": "1", "last_page": "34"},
            "primary_topic": {"display_name": "Merger and Competition Analysis"},
            "is_retracted": False,
        },
        {   # a second, closed-access record with no abstract and a comma-bearing DOI
            "id": "https://openalex.org/W3012345678",
            "doi": "https://doi.org/10.5555/ijpl.2021.0042",
            "title": "Tacit Collusion in Banking Oligopolies",
            "publication_year": 2021,
            "type": "article",
            "authorships": [{"author": {"display_name": "A. Rao"}}],
            "primary_location": {"source": {"display_name": "Journal of Banking Regulation",
                                            "type": "journal", "is_in_doaj": True},
                                  "landing_page_url": "https://example.org/tacit"},
            "open_access": {"is_oa": False, "oa_status": "closed", "oa_url": None},
            "cited_by_count": 3,
            "referenced_works": [],
            "ids": {"openalex": "https://openalex.org/W3012345678"},
            "biblio": {"volume": "12", "issue": "3", "first_page": "100", "last_page": "118"},
        },
    ],
}


def test_openalex_keyword_params_are_documented():
    gw, adapter = FakeGateway([OPENALEX_FIXTURE]), OpenAlexAdapter(settings())
    adapter.search(gw, request('"algorithmic collusion" India', year_from=2019, year_to=2024,
                               open_access_only=True, peer_reviewed_only=True))
    url, kwargs = gw.json_calls[0][1], gw.json_calls[0][2]
    params = kwargs["params"]
    assert url == "https://api.openalex.org/works"
    assert kwargs["provider"] == "openalex" and kwargs["cost_class"] is CostClass.FREE
    assert params["search"] == '"algorithmic collusion" India'      # exact phrase preserved
    assert params["per_page"] == 5
    assert "from_publication_date:2019-01-01" in params["filter"]
    assert "to_publication_date:2024-12-31" in params["filter"]
    assert "open_access.is_oa:true" in params["filter"]
    assert "primary_location.source.is_in_doaj:true" in params["filter"]  # review proxy
    assert params["mailto"] == "scholar@example.org"                # polite pooling
    assert "api_key" not in params                                  # only when configured


def test_openalex_sends_api_key_only_when_configured():
    adapter = OpenAlexAdapter(settings(openalex_api_key="OA-KEY"))
    params = adapter.build_params(request("x"))
    assert params["api_key"] == "OA-KEY"
    assert "api_key" not in OpenAlexAdapter(settings()).build_params(request("x"))


def test_openalex_author_and_title_and_doi_params():
    adapter = OpenAlexAdapter(settings())
    assert "raw_author_name.search:Eschenbaum" in adapter.build_params(
        request("collusion", author="Eschenbaum"))["filter"]
    title_params = adapter.build_params(request("", title="Robust Algorithmic Collusion"))
    assert title_params["filter"].startswith("display_name.search:Robust Algorithmic Collusion")
    assert "search" not in title_params
    doi_params = adapter.build_params(request("10.1234/x", doi="https://doi.org/10.1234/x"))
    assert doi_params["filter"] == "doi:https://doi.org/10.1234/x"   # no language narrowing
    assert "search" not in doi_params


def test_openalex_sort_and_journal_issn_params():
    adapter = OpenAlexAdapter(settings())
    assert adapter.build_params(request("x", sort="citations"))["sort"] == "cited_by_count:desc"
    journal = adapter.build_params(request("antitrust", journal="0140-6736"))
    assert "primary_location.source.issn:0140-6736" in journal["filter"]
    named = adapter.build_params(request("antitrust", journal="The Lancet"))
    assert "The Lancet" in named["search"] and "issn" not in named.get("filter", "")


def test_openalex_abstract_inverted_index_reconstruction():
    inverted = {"collusion": [2], "algorithmic": [1], "is": [0], "real": [3], "maybe": [2]}
    assert abstract_from_inverted_index(inverted) == "is algorithmic collusion real"  # dup position dropped
    assert abstract_from_inverted_index({}) == ""
    assert abstract_from_inverted_index(None) == ""
    assert abstract_from_inverted_index({"bad": "not-a-list"}) == ""
    assert abstract_from_inverted_index({"a": [1], "b": [0]}) == "b a"


def test_short_id_strips_openalex_urls():
    assert short_id("https://openalex.org/W4226290119") == "W4226290119"
    assert short_id("W123") == "W123"
    assert short_id(None) == ""


def test_openalex_record_mapping_from_fixture():
    gw, adapter = FakeGateway([OPENALEX_FIXTURE]), OpenAlexAdapter(settings())
    response = adapter.search(gw, request("algorithmic collusion"))
    assert response.provider == "openalex" and response.status == "OK"
    assert response.total_available == 41229 and response.count == 2
    first = response.records[0]
    assert first.year == 2022 and first.citation_count == 21
    assert first.doi == "10.48550/arxiv.2201.00345"
    assert first.external_ids["openalex"] == "W4226290119"
    assert first.external_ids["arxiv"] == "2201.00345"
    assert first.abstract.startswith("We study algorithmic collusion when firms share")
    assert "sustain supra-competitive prices." in first.abstract
    assert [a.split()[-1] for a in first.authors[:2]] == ["Eschenbaum", "Esenberger"]
    assert first.source_type is SourceType.PREPRINT
    assert first.kind is SourceKind.SCHOLARLY_PUBLICATION
    assert first.access is RetrievalAccess.FULL_TEXT_OPEN and first.is_open_access is True
    assert first.fulltext_url == "https://arxiv.org/pdf/2201.00345"
    assert first.pages == "1-34" and first.subject_area == "Merger and Competition Analysis"
    # a preprint is not peer reviewed, whatever the index says
    assert first.peer_reviewed is False and "preprint" in first.peer_review_basis.lower()
    closed = response.records[1]
    assert closed.access is RetrievalAccess.METADATA_ONLY and closed.fulltext_url == ""
    assert closed.peer_reviewed is True and "DOAJ" in closed.peer_review_basis
    assert closed.referenced_work_count == 0


def test_openalex_dedupe_key_prefers_doi():
    adapter, gw = OpenAlexAdapter(settings()), FakeGateway([OPENALEX_FIXTURE])
    record = adapter.search(gw, request("x")).records[0]
    assert record.key == "doi:10.48550/arxiv.2201.00345"
    no_doi = adapter.to_record({"id": "https://openalex.org/W9", "title": "Only a Title"})
    assert no_doi.key.startswith("title:")


def test_openalex_rejects_invalid_doi_but_keeps_evidence():
    adapter = OpenAlexAdapter(settings())
    record = adapter.to_record({"id": "https://openalex.org/W9", "title": "Broken DOI Paper",
                               "doi": "https://doi.org/10.not-a-real-doi/whatever"})
    assert record.doi == "" and record.external_ids["invalid_doi"] == "10.not-a-real-doi/whatever"
    assert record.key.startswith("title:")


def test_openalex_skips_malformed_upstream_records():
    broken = {"meta": {"count": 5}, "results": [
        None, "a string", 42, {"no_title": True}, {"title": "   "},
        OPENALEX_FIXTURE["results"][1],
    ]}
    gw, adapter = FakeGateway([broken]), OpenAlexAdapter(settings())
    response = adapter.search(gw, request("x"))
    assert [r.title for r in response.records] == ["Tacit Collusion in Banking Oligopolies"]


def test_openalex_referenced_works_batches_ids():
    adapter = OpenAlexAdapter(settings())
    ids = [f"https://openalex.org/W{1000 + i}" for i in range(30)]
    source = adapter.to_record({**OPENALEX_FIXTURE["results"][0], "referenced_works": ids})
    page = {"meta": {"count": 1}, "results": [OPENALEX_FIXTURE["results"][1]]}
    gw = FakeGateway([page, page])
    records = adapter.referenced_works(gw, source)
    assert len(gw.json_calls) == 2                      # 25 ids per request
    first_filter = gw.params(0)["filter"]
    assert first_filter.startswith("ids.openalex:W1000|W1001") and "W1024" in first_filter
    assert "W1025" in gw.params(1)["filter"] and "W1000" not in gw.params(1)["filter"]
    assert len(records) == 2


def test_openalex_citing_and_related_use_documented_filters():
    adapter, page = OpenAlexAdapter(settings()), {"meta": {"count": 1}, "results": [
        OPENALEX_FIXTURE["results"][1]]}
    source = adapter.to_record(OPENALEX_FIXTURE["results"][0])
    gw = FakeGateway([page, page])
    adapter.citing_works(gw, source)
    adapter.related_papers(gw, source, limit=5)
    assert gw.params(0)["filter"] == "cites:W4226290119"
    assert gw.params(1)["filter"] == "related_to:W4226290119"
    assert gw.params(0)["sort"] == "cited_by_count:desc"


def test_openalex_rate_limit_propagates():
    gw = FakeGateway([ProviderUnavailable("openalex", "HTTP 429 for https://api.openalex.org/works")])
    with pytest.raises(ProviderUnavailable):
        OpenAlexAdapter(settings()).search(gw, request("algorithmic collusion"))


OPENALEX_BY_DOI = {"meta": {"count": 1}, "results": [OPENALEX_FIXTURE["results"][1]]}


def test_openalex_by_doi_matches_normalised_doi():
    gw, adapter = FakeGateway([OPENALEX_BY_DOI]), OpenAlexAdapter(settings())
    record = adapter.by_doi(gw, "DOI:10.5555/IJPL.2021.0042 ")
    assert record is not None and record.doi == "10.5555/ijpl.2021.0042"
    assert gw.params(0)["filter"].startswith("doi:https://doi.org/10.5555/ijpl.2021.0042")
    assert gw.params(0)["filter"].endswith("10.5555/ijpl.2021.0042")   # no language narrowing
    empty, no_call = FakeGateway([{"meta": {"count": 0}, "results": []}]), FakeGateway([])
    assert adapter.by_doi(empty, "10.5555/not.in.openalex") is None   # looked up, not found
    assert adapter.by_doi(no_call, "not-a-doi-at-all") is None
    assert no_call.calls == []          # a malformed identifier never costs a request


# ====================================================================== Crossref

CROSSREF_FIXTURE = {
    "status": "ok", "message-type": "work-list", "message": {
        "total-results": 6274, "items-per-page": 2,
        "items": [
            {
                "DOI": "10.1093/jaenfo/jnaa040",
                "type": "journal-article",
                "created": {"date-parts": [[2021, 1, 14]]},
                "source": "Crossref",
                "title": ["Algorithmic Collusion: A Liability Rule for the Digital Market"],
                "container-title": ["Journal of European Competition Law & Practice"],
                "publisher": "Oxford University Press",
                "issued": {"date-parts": [[2020, 11, 30]]},
                "published-print": {"date-parts": [[2021, 2, 1]]},
                "volume": "11", "issue": "8", "page": "501-520",
                "category": ["abstract"],
                "is-referenced-by-count": 17,
                "reference-count": 2, "references-count": 2,
                "ISSN": ["2041-5079"], "issn-type": [{"value": "2041-5079", "type": "print"}],
                "language": "en",
                "author": [{"given": "Manisha", "family": "Deshpande", "sequence": "first",
                            "affiliation": [], "role": [{"vocabulary": "crossref", "role": "author"}]},
                           {"ORCID": "https://orcid.org/0000-0002-1825-0097",
                            "authenticated-orcid": False, "given": "Kai", "family": "Zenner",
                            "sequence": "additional"}],
                "license": [{"URL": "https://creativecommons.org/licenses/by/4.0/",
                             "delay-in-days": 180, "content-version": "vor"}],
                "link": [{"URL": "https://academic.oup.com/jecpl/article-pdf/11/8/501/1.pdf",
                          "content-type": "unspecified", "content-version": "vor",
                          "intended-application": "similarity-checking"}],
                "resource": {"primary": {"URL": "https://academic.oup.com/jecpl/article/11/8/501"}},
                "assertion": [{"value": "Oxford University Press", "name": "publisher",
                               "label": "This article is maintained by"}],
                "update-policy": "https://doi.org/10.1093/journals",
                "reference": [
                    {"key": "ref1", "doi-asserted-by": "crossref", "DOI": "10.1016/j.ject.2024.10.001",
                     "article-title": "Deciphering algorithmic collusion", "author": "M. Baker",
                     "year": "2024", "journal-title": "Journal of Economic Theory"},
                    {"key": "ref2", "unstructured": "RBI, Report on Digital Lending (2022)."},
                ],
                "subject": [{"name": "Competition Law"}],
                "abstract": "<jats:p>Examines whether sharing a pricing algorithm constitutes "
                            "a concerted practice under Indian and EU law.</jats:p>",
            },
            {   # a preprint deposit: type says it was not reviewed
                "DOI": "10.2139/ssrn.3733743", "type": "posted-content",
                "title": ["Algorithmic Collusion and Algorithmic Compliance"],
                "container-title": ["SSRN"], "publisher": "Elsevier BV",
                "posted": {"date-parts": [[2020, 11, 1]]}, "issued": {"date-parts": [[2020]]},
                "is-referenced-by-count": 3, "reference-count": 0, "references-count": 0,
            },
            {"DOI": "10.5555/broken"},            # no title: must be skipped, not crash
            "junk",
        ],
    },
}


def test_crossref_keyword_params():
    gw, adapter = FakeGateway([CROSSREF_FIXTURE]), CrossrefAdapter(settings())
    adapter.search(gw, request("algorithmic collusion India", year_from=2019, year_to=2024))
    url, kwargs = gw.json_calls[0][1], gw.json_calls[0][2]
    params = kwargs["params"]
    assert url == "https://api.crossref.org/works"
    assert params["query.bibliographic"] == "algorithmic collusion India"
    assert params["rows"] == 5 and params["mailto"] == "scholar@example.org"
    assert params["filter"] == "from-pub-date:2019-01-01,until-pub-date:2024-12-31"
    assert "DOI" in params["select"] and "assertion" in params["select"]


def test_crossref_title_author_journal_and_phrase_params():
    adapter = CrossrefAdapter(settings())
    title = adapter.build_params(request('"Algorithmic Collusion"', title="Algorithmic Collusion"))
    assert title["query.title"] == "Algorithmic Collusion" and "query.bibliographic" not in title
    author = adapter.build_params(request("collusion", author="Deshpande"))
    assert author["query.author"] == "Deshpande" and author["query.bibliographic"] == "collusion"
    journal = adapter.build_params(request("collusion", journal="Journal of Economic Theory"))
    assert journal["query.container-title"] == "Journal of Economic Theory"
    peer = adapter.build_params(request("x", peer_reviewed_only=True))
    assert "type:journal-article" in peer["filter"]     # honest proxy, not a claim


def test_crossref_date_parts_handling():
    assert date_parts({"published-print": {"date-parts": [[2021, 2, 1]]}}, "published-print") == (2021, "2021-02-01")
    assert date_parts({"issued": {"date-parts": [[2020]]}}, "issued") == (2020, "2020")
    assert date_parts({"issued": {"date-parts": [[None]]}}, "issued") == (None, "")
    assert date_parts({"issued": {"date-parts": []}}, "issued") == (None, "")
    assert date_parts({"issued": "not-a-dict"}, "issued") == (None, "")
    assert date_parts({}, "issued") == (None, "")


def test_crossref_record_mapping_from_fixture():
    gw, adapter = FakeGateway([CROSSREF_FIXTURE]), CrossrefAdapter(settings())
    response = adapter.search(gw, request("algorithmic collusion"))
    assert response.status == "OK" and response.total_available == 6274
    assert response.count == 2                                   # the two junk items dropped
    paper = response.records[0]
    assert paper.doi == "10.1093/jaenfo/jnaa040"
    assert paper.title == "Algorithmic Collusion: A Liability Rule for the Digital Market"
    assert paper.venue == "Journal of European Competition Law & Practice"
    assert paper.year == 2021 and paper.published_on == "2021-02-01"
    assert paper.citation_count == 17 and paper.referenced_work_count == 2
    assert paper.authors == ["Manisha Deshpande", "Kai Zenner"]
    assert paper.volume == "11" and paper.issue == "8" and paper.pages == "501-520"
    assert paper.access is RetrievalAccess.FULL_TEXT_OPEN        # CC BY licence asserted
    assert "creativecommons.org/licenses/by/4.0" in paper.external_ids["licence"]
    assert paper.external_ids["issns"] == ["2041-5079"]
    assert "Examines whether sharing a pricing algorithm" in paper.abstract
    assert "<jats:p>" not in paper.abstract
    assert paper.key == "doi:10.1093/jaenfo/jnaa040"


def test_crossref_never_claims_peer_review_from_index_membership():
    gw, adapter = FakeGateway([CROSSREF_FIXTURE]), CrossrefAdapter(settings())
    paper, preprint = adapter.search(gw, request("x")).records
    assert paper.peer_reviewed is None                       # journal article, no review deposit
    assert "inclusion in Crossref is not evidence of review" in paper.peer_review_basis
    assert preprint.peer_reviewed is False                   # posted-content
    assert preprint.source_type is SourceType.PREPRINT
    assert preprint.year == 2020


def test_crossref_deposit_review_evidence_is_honoured():
    adapter = CrossrefAdapter(settings())
    reviewed = adapter.to_record({"DOI": "10.1/x", "title": ["R"], "type": "journal-article",
                                  "peer-review": [{"status": "reviewed"}]})
    assert reviewed.peer_reviewed is True and "deposit" in reviewed.peer_review_basis
    asserted = adapter.to_record({"DOI": "10.1/y", "title": ["A"], "type": "journal-article",
                                  "assertion": [{"name": "reviewedby", "value": "peer review"}]})
    assert asserted.peer_reviewed is True


def test_crossref_by_doi_uses_single_work_route():
    body = {"status": "ok", "message-type": "work", "message": {
        "DOI": "10.1371/journal.pone.0266781", "type": "journal-article",
        "title": ["6 month serologic response to the Pfizer-BioNTech COVID-19 vaccine"],
        "container-title": ["PLOS ONE"], "publisher": "Public Library of Science (PLoS)",
        "published-online": {"date-parts": [[2022, 4, 18]]}, "is-referenced-by-count": 6,
        "references-count": 9, "license": [{"URL": "https://creativecommons.org/licenses/by/4.0/"}],
        "reference": [{"DOI": "10.1038/s41401-020-0485-4", "article-title": "Structural properties"}]}}
    gw, adapter = FakeGateway([body]), CrossrefAdapter(settings())
    record = adapter.by_doi(gw, "https://doi.org/10.1371/journal.pone.0266781")
    url = gw.json_calls[0][1]
    assert url == "https://api.crossref.org/works/10.1371/journal.pone.0266781"
    assert record.doi == "10.1371/journal.pone.0266781" and record.year == 2022
    assert record.venue == "PLOS ONE" and record.citation_count == 6


def test_crossref_by_doi_tolerates_unknown_doi_but_raises_on_rate_limit():
    adapter = CrossrefAdapter(settings())
    missing = ProviderUnavailable("crossref",
                                  "HTTP 404 for https://api.crossref.org/works/10.5555/absent.2026")
    assert adapter.by_doi(FakeGateway([missing]), "10.5555/absent.2026") is None
    limited = ProviderUnavailable("crossref",
                                  "HTTP 429 for https://api.crossref.org/works/10.5555/absent.2026")
    with pytest.raises(ProviderUnavailable):
        adapter.by_doi(FakeGateway([limited]), "10.5555/absent.2026")


def test_crossref_does_not_query_for_a_string_that_cannot_be_a_doi():
    adapter, gw = CrossrefAdapter(settings()), FakeGateway([])
    assert adapter.by_doi(gw, "not-a-doi-at-all") is None
    assert gw.calls == []          # no request spent on a malformed identifier


def test_crossref_referenced_works_from_deposit():
    adapter = CrossrefAdapter(settings())
    body = {"status": "ok", "message": {
        "DOI": "10.1093/jaenfo/jnaa040", "title": ["Host"], "type": "journal-article",
        "reference": CROSSREF_FIXTURE["message"]["items"][0]["reference"] + [{"nonsense": True}]}}
    gw = FakeGateway([body])
    host = adapter.make_record(provider_record_id="10.1093/jaenfo/jnaa040", title="Host",
                               doi="10.1093/jaenfo/jnaa040")
    refs = adapter.referenced_works(gw, host)
    assert [r.doi for r in refs] == ["10.1016/j.ject.2024.10.001", ""]
    assert refs[0].year == 2024 and refs[0].venue == "Journal of Economic Theory"
    assert "Report on Digital Lending" in refs[1].title            # unstructured string kept
    assert adapter.citing_works(gw, host) == []                    # no documented route, by design


def test_crossref_invalid_doi_and_malformed_items():
    adapter = CrossrefAdapter(settings())
    record = adapter.to_record({"DOI": "not a doi", "title": ["B"]}
                              )
    assert record.doi == "" and record.external_ids["invalid_doi"] == "not a doi"
    items = [{"title": ["No DOI"]}, {"no": "title"}, None, [], {"title": []}]
    gw = FakeGateway([{"message": {"items": items, "total-results": 5}}])
    response = adapter.search(gw, request("x"))
    assert [r.title for r in response.records] == ["No DOI"]


def test_crossref_server_error_propagates():
    gw = FakeGateway([ProviderUnavailable("crossref", "HTTP 503 for https://api.crossref.org/works")])
    with pytest.raises(ProviderUnavailable) as excinfo:
        CrossrefAdapter(settings()).search(gw, request("x"))
    assert excinfo.value.provider == "crossref"


# ======================================================================== DOAJ

DOAJ_FIXTURE = {
    "total": 15, "page": 1, "pageSize": 2, "timestamp": "2026-12-11T15:52:09.514720Z",
    "query": '"algorithmic collusion"', "next": None, "last": 8,
    "results": [
        {"last_updated": "2025-08-19T18:28:40Z", "created_date": "2022-01-01T00:00:00Z",
         "id": "1f2a3b4c5d6e7f8091a2b3c4d5e6f708",
         "bibjson": {
             "identifier": [{"id": "2499-8249", "type": "pissn"},
                            {"id": "10.15166/2499-8249/519", "type": "doi"}],
             "journal": {"volume": "2021 6", "number": "2", "country": "IT",
                         "issns": ["2499-8249"],
                         "publisher": "European Papers (www.europeanpapers.eu)",
                         "language": ["EN", "IT"], "title": "European Papers"},
             "month": "11", "end_page": "1228", "year": "2021", "start_page": "1193",
             "title": "The Misleading Consequences of Comparing Algorithmic and Tacit Collusion",
             "abstract": "Due to digital markets' transparency, algorithmic collusion may occur "
                         "even if algorithms are designed to maximize profits rather than to conspire.",
             "author": [{"affiliation": "University of Turin", "name": "Luca Calzolari"}],
             "keywords": ["competition law", "algorithms", "algorithmic collusion"],
             "link": [{"type": "fulltext",
                       "url": "https://www.europeanpapers.eu/en/e-journal/misleading-consequences"}],
             "subject": [{"code": "K", "scheme": "LCC", "term": "Law"}],
         }},
        {"id": "aaaabbbbccccddddeeeeffff00001111",
         "bibjson": {"title": "Nefarious Algorithms: Rent-Fixing via Algorithmic Collusion",
                     "doi": "10.3390/su15043210", "year": "2023", "month": "2",
                     "author": [{"name": "Ana Pereira"}, {"name": "Rahul Menon"}],
                     "journal": {"title": "Sustainability", "volume": "15", "number": "4",
                                 "country": "CH", "publisher": "MDPI AG"},
                     "link": [{"url": "https://www.mdpi.com/2071-1050/15/4/3210/pdf"}],
                     "identifier": [{"id": "2071-1050", "type": "eissn"}]}},
        {"bibjson": {"no_title": "unusable"}},      # skipped, not fatal
        {"no_bibjson": True},
    ],
}


def test_doaj_query_string_carries_every_constraint_and_filter_is_never_sent():
    gw, adapter = FakeGateway([DOAJ_FIXTURE]), DoajAdapter(settings())
    adapter.search(gw, request('"algorithmic collusion" banking', year_from=2019, year_to=2024))
    url, kwargs = gw.json_calls[0][1], gw.json_calls[0][2]
    assert url.startswith("https://doaj.org/api/search/articles/")
    from urllib.parse import unquote
    decoded = unquote(url.split("articles/", 1)[1])
    assert '"algorithmic collusion"' in decoded
    assert "bibjson.year:[2019 TO 2024]" in decoded
    assert kwargs["params"]["pageSize"] == 5
    assert "filter" not in kwargs["params"]           # DOAJ v4 ignores `filter` entirely
    assert "filter=" not in url


def test_doaj_title_author_journal_and_doi_queries():
    from urllib.parse import unquote
    adapter = DoajAdapter(settings())
    gw = FakeGateway([DOAJ_FIXTURE] * 4)
    adapter.search(gw, request("x", title="Misleading Consequences"))
    adapter.search(gw, request("x", author="Luca Calzolari"))
    adapter.search(gw, request("x", journal="European Papers", year_from=2021, year_to=2021))
    adapter.search(gw, request("10.15166/2499-8249/519", doi="10.15166/2499-8249/519"))
    queries = [unquote(c[1].split("articles/", 1)[1]) for c in gw.json_calls]
    assert 'title:"Misleading Consequences"' in queries[0]
    assert 'bibjson.author.name:"Luca Calzolari"' in queries[1]
    assert 'bibjson.journal.title:"European Papers"' in queries[2] and "bibjson.year:2021" in queries[2]
    assert queries[3].startswith("doi:10.15166/2499-8249/519")
    assert "x" not in queries[3]                       # DOI lookup replaces the text query


def test_doaj_record_mapping_from_fixture():
    gw, adapter = FakeGateway([DOAJ_FIXTURE]), DoajAdapter(settings())
    response = adapter.search(gw, request('"algorithmic collusion"'))
    assert response.status == "OK" and response.total_available == 15 and response.count == 2
    paper = response.records[0]
    assert paper.title.startswith("The Misleading Consequences")
    assert paper.doi == "10.15166/2499-8249/519"       # lifted out of bibjson.identifier
    assert paper.external_ids["issns"] == ["2499-8249"]
    assert paper.authors == ["Luca Calzolari"] and paper.year == 2021
    assert paper.published_on == "2021-11-01"
    assert paper.venue == "European Papers" and paper.volume == "2021 6" and paper.issue == "2"
    assert paper.pages == "1193-1228"
    assert paper.jurisdiction == "" and paper.language == "en"
    assert paper.access is RetrievalAccess.FULL_TEXT_OPEN
    assert paper.is_open_access is True and paper.peer_reviewed is True
    assert paper.peer_review_basis == PEER_REVIEW_BASIS
    assert paper.fulltext_url.endswith("/misleading-consequences")
    assert paper.subject_area == "Law"
    assert paper.key == "doi:10.15166/2499-8249/519"
    second = response.records[1]
    assert second.doi == "10.3390/su15043210" and second.year == 2023


def test_doaj_peer_review_basis_states_journal_level_evidence_only():
    assert "journal record was checked, not the article" in PEER_REVIEW_BASIS
    adapter, gw = DoajAdapter(settings()), FakeGateway([DOAJ_FIXTURE])
    paper = adapter.search(gw, request("x")).records[0]
    assert paper.peer_reviewed is True
    assert "article" in paper.peer_review_basis.lower()


def test_doaj_reports_truncation_and_lacks_citation_support():
    adapter = DoajAdapter(settings())
    gw = FakeGateway([DOAJ_FIXTURE])
    response = adapter.search(gw, request("x"))
    assert "DOAJ reports 15 matches" in response.access_limitations
    assert not adapter.supports("citation_discovery")
    assert adapter.referenced_works(FakeGateway([]), response.records[0]) == []
    assert adapter.citing_works(FakeGateway([]), response.records[0]) == []


def test_doaj_empty_query_and_errors():
    adapter = DoajAdapter(settings())
    empty = FakeGateway([])
    response = adapter.search(empty, request(""))
    assert response.status == "EMPTY" and empty.calls == []
    with pytest.raises(ProviderUnavailable):
        adapter.search(FakeGateway([ProviderUnavailable("doaj", "HTTP 500 for https://doaj.org/api")]),
                       request("collusion"))


def test_doaj_by_doi_via_query_string():
    gw, adapter = FakeGateway([DOAJ_FIXTURE]), DoajAdapter(settings())
    record = adapter.by_doi(gw, "10.15166/2499-8249/519")
    assert record is not None and record.doi == "10.15166/2499-8249/519"
    assert gw.params(0)["pageSize"] == 5


# ============================================================ Semantic Scholar

S2_FIXTURE = {
    "total": 3512, "offset": 0, "next": 2,
    "data": [
        {"paperId": "649def34f8be52c8b66281af98ae884c09aef38b",
         "title": "Algorithmic Collusion by Artificial Intelligence",
         "abstract": "Two firms using the same pricing algorithm may collude without communicating.",
         "year": 2021, "publicationDate": "2021-06-30",
         "venue": "Journal of Competition Law & Economics",
         "publicationVenue": {"id": "2c2bbd1f", "name": "Journal of Competition Law & Economics",
                              "type": "journal", "alternate_names": ["JCLE"]},
         "publicationTypes": ["JournalArticle"],
         "authors": [{"authorId": "19509335", "name": "Ezra Harmston"},
                     {"authorId": "48921983", "name": "Vivek Sharma"}],
         "externalIds": {"DOI": "10.1093/joclaw/ecab012", "CorpusId": 236148774,
                         "MAG": 3122988718, "ARXIV": "2106.00123"},
         "url": "https://www.semanticscholar.org/paper/649def34f8be52c8b66281af98ae884c09aef38b",
         "citationCount": 42, "referenceCount": 51, "isOpenAccess": True,
         "openAccessPdf": {"url": "https://academic.oup.com/joclaw/article-pdf/17/2/201.pdf",
                           "status": "BRONZE"},
         "fieldsOfStudy": ["Economics", "Computer Science"],
         "s2FieldsOfStudy": [{"category": "Economics", "source": "external"},
                             {"category": "Computer Science", "source": "s2-fos-model"}],
         "journal": {"name": "Journal of Competition Law & Economics", "volume": "17", "pages": "201-232"},
         "textAvailability": "Public"},
        {"paperId": "00112233445566778899aabbccddeeff00112233", "title": "Reinforcement-Learning Cartels",
         "year": 2023, "externalIds": {"CorpusId": 1234}, "authors": [],
         "publicationTypes": ["Preprint"], "citationCount": 1, "referenceCount": 2,
         "isOpenAccess": False, "openAccessPdf": {"url": "", "status": "CLOSED"}},
        {"title": None},              # unusable: skipped
        "not-a-dict",
    ],
}
S2_REFERENCES = {"offset": 0, "next": None, "data": [
    {"contexts": ["see prior work"], "isInfluential": True,
     "citedPaper": {"paperId": "a" * 40, "title": "Tacit Collusion in Experimental Markets",
                    "year": 2019, "externalIds": {"DOI": "10.1257/aer.20171234"},
                    "citationCount": 88, "isOpenAccess": False, "authors": [{"name": "J. Kalisvaart"}]}},
    {"citedPaper": {"paperId": "b" * 40, "title": "Pricing Algorithms and the Law"}},
]}
S2_CITATIONS = {"offset": 0, "data": [
    {"citingPaper": {"paperId": "c" * 40, "title": "Indian Bank Card Surcharges and Algorithmic Pricing",
                    "year": 2024, "externalIds": {"DOI": "10.5555/india.2024.1"}}},
]}


def test_semantic_scholar_search_params_and_fields():
    gw, adapter = FakeGateway([S2_FIXTURE]), SemanticScholarAdapter(settings())
    adapter.search(gw, request("algorithmic collusion", limit=10))
    url, kwargs = gw.json_calls[0][1], gw.json_calls[0][2]
    assert url == "https://api.semanticscholar.org/graph/v1/paper/search"
    params = kwargs["params"]
    assert params["query"] == "algorithmic collusion" and params["limit"] == 10
    assert "externalIds" in params["fields"] and "openAccessPdf" in params["fields"]
    assert kwargs["cost_class"] is CostClass.FREE_KEY_REQUIRED
    assert adapter.cost_class is CostClass.FREE_KEY_REQUIRED and adapter.requires_key is False
    assert gw.headers(0) == {}                          # keyless by default


def test_semantic_scholar_sends_x_api_key_header_when_configured():
    gw = FakeGateway([S2_FIXTURE])
    SemanticScholarAdapter(settings(semantic_scholar_api_key="S2KEY")).search(gw, request("x"))
    assert gw.headers(0) == {"x-api-key": "S2KEY"}


def test_semantic_scholar_record_mapping_from_fixture():
    gw, adapter = FakeGateway([S2_FIXTURE]), SemanticScholarAdapter(settings())
    response = adapter.search(gw, request("algorithmic collusion", limit=10))
    assert response.count == 2 and response.total_available == 3512
    paper = response.records[0]
    assert paper.doi == "10.1093/joclaw/ecab012"
    assert paper.external_ids["s2"] == "649def34f8be52c8b66281af98ae884c09aef38b"
    assert paper.external_ids["corpusid"] == "236148774" and paper.external_ids["arxiv"] == "2106.00123"
    assert paper.venue == "Journal of Competition Law & Economics"
    assert paper.authors == ["Ezra Harmston", "Vivek Sharma"]
    assert paper.year == 2021 and paper.published_on == "2021-06-30"
    assert paper.citation_count == 42 and paper.referenced_work_count == 51
    assert paper.volume == "17" and paper.pages == "201-232"
    assert paper.access is RetrievalAccess.FULL_TEXT_OPEN and paper.fulltext_url.endswith(".pdf")
    assert paper.source_type is SourceType.ACADEMIC_ARTICLE
    assert paper.peer_reviewed is None and "index presence is not evidence" in paper.peer_review_basis
    assert paper.key == "doi:10.1093/joclaw/ecab012"
    preprint = response.records[1]
    assert preprint.peer_reviewed is False and preprint.source_type is SourceType.PREPRINT
    assert preprint.access is RetrievalAccess.METADATA_ONLY


def test_semantic_scholar_year_window_is_applied_locally():
    gw, adapter = FakeGateway([S2_FIXTURE]), SemanticScholarAdapter(settings())
    response = adapter.search(gw, request("collusion", year_from=2022))
    assert [r.year for r in response.records] == [2023]          # 2021 filtered out client-side
    params = gw.params(0)
    assert "yearFilter" not in params and "year" not in params   # no undocumented param invented


def test_semantic_scholar_notes_truncation_and_keyless_limits():
    gw, adapter = FakeGateway([S2_FIXTURE]), SemanticScholarAdapter(settings())
    limitations = adapter.search(gw, request("x", limit=2)).access_limitations
    assert "Keyless Semantic Scholar" in limitations
    assert "Truncated" in limitations and "3512 matches" in limitations


def test_semantic_scholar_by_doi_and_neighbours_unwrap_wrapped_papers():
    adapter = SemanticScholarAdapter(settings())
    lookup = FakeGateway([{"paperId": "d" * 40, "title": "Collusion Detection", "year": 2022,
                           "externalIds": {"DOI": "10.1093/joclaw/ecab099", "ARXIV": "2205.01122"}}])
    record = adapter.by_doi(lookup, "10.1093/joclaw/ecab099")
    # documented single-paper route with the documented `DOI:` id prefix; `ARXIV` arrives
    # upper-cased in real payloads, so the mapping matches id keys case-insensitively
    assert lookup.json_calls[0][1] == (
        "https://api.semanticscholar.org/graph/v1/paper/DOI:10.1093/joclaw/ecab099")
    assert record.doi == "10.1093/joclaw/ecab099"
    assert record.external_ids["arxiv"] == "2205.01122"

    host = adapter.to_record(S2_FIXTURE["data"][0])
    gw = FakeGateway([S2_REFERENCES, S2_CITATIONS])
    refs, cites = adapter.referenced_works(gw, host), adapter.citing_works(gw, host)
    assert gw.json_calls[0][1].endswith("/references") and gw.json_calls[1][1].endswith("/citations")
    assert "citedPaper.title" in gw.params(0)["fields"]
    assert [r.title for r in refs] == ["Tacit Collusion in Experimental Markets",
                                       "Pricing Algorithms and the Law"]
    assert refs[0].doi == "10.1257/aer.20171234" and refs[0].external_ids["influential_in_context"] is True
    assert cites[0].title.startswith("Indian Bank Card")
    assert refs[0].key == "doi:10.1257/aer.20171234"


def test_semantic_scholar_malformed_and_unreachable():
    adapter = SemanticScholarAdapter(settings())
    gw = FakeGateway([{"data": [None, {"no": "title"}, "x"]},
                      ProviderUnavailable("semantic_scholar",
                                          "HTTP 429 for https://api.semanticscholar.org/graph/v1/paper/search")])
    assert adapter.search(gw, request("x")).records == []
    with pytest.raises(ProviderUnavailable):
        adapter.search(gw, request("x"))


# ========================================================================= arXiv

ARXIV_ATOM = """<?xml version='1.0' encoding='UTF-8'?>
<feed xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/"
      xmlns:arxiv="http://arxiv.org/schemas/atom" xmlns="http://www.w3.org/2005/Atom">
  <id>https://arxiv.org/api/kMla2m3LSIS69coxSPogyOA0W7A</id>
  <title>arXiv Query: search_query=all:"algorithmic collusion"&amp;start=0&amp;max_results=2</title>
  <updated>2026-12-11T15:49:09Z</updated>
  <opensearch:itemsPerPage>2</opensearch:itemsPerPage>
  <opensearch:totalResults>57</opensearch:totalResults>
  <opensearch:startIndex>0</opensearch:startIndex>
  <entry>
    <id>http://arxiv.org/abs/1802.08061v1</id>
    <title>Algorithmic Collusion in Cournot Duopoly Market: Evidence from Experimental Economics</title>
    <updated>2018-02-21T18:34:27Z</updated>
    <published>2018-02-22T00:00:00Z</published>
    <summary>Algorithmic collusion is an emerging concept in current artificial intelligence age.
    Whether algorithmic collusion is a creditable threat remains as an argument.</summary>
    <arxiv:comment>The manuscript is 18 pages, 6 figures</arxiv:comment>
    <arxiv:primary_category term="econ.GN" scheme="http://arxiv.org/schemas/atom"/>
    <author><name>Chen-Wei Lee</name></author>
    <author><name>Yuancheng Xu</name></author>
    <category term="econ.GN" scheme="http://arxiv.org/schemas/atom"/>
    <category term="cs.GT" scheme="http://arxiv.org/schemas/atom"/>
    <link href="https://arxiv.org/abs/1802.08061v1" rel="alternate" type="text/html"/>
    <link href="https://arxiv.org/pdf/1802.08061v1" rel="related" type="application/pdf" title="pdf"/>
    <arxiv:doi>10.3905/jpm.2020.1.012</arxiv:doi>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/math.GT/0309136v1</id>
    <title>Robust Algorithmic Collusion</title>
    <published>2003-09-25T00:00:00Z</published>
    <summary>Legacy-format identifier handling.</summary>
    <author><name>Joe Harrington</name></author>
    <link href="https://arxiv.org/abs/math.GT/0309136v1" rel="alternate" type="text/html"/>
  </entry>
  <entry>
    <id>oai:arXiv.org:not-an-id</id><title/>
  </entry>
</feed>
""".encode("utf-8")


def test_arxiv_builds_documented_search_query():
    gw, adapter = FakeGateway(bytes_payloads=[ARXIV_ATOM]), ArxivAdapter(settings())
    adapter.search(gw, request("algorithmic collusion banking"))
    url, kwargs = gw.bytes_calls[0][1], gw.bytes_calls[0][2]
    assert url == "http://export.arxiv.org/api/query"
    params = kwargs["params"]
    assert params["search_query"] == "all:algorithmic all:collusion all:banking"
    assert params["max_results"] == 5 and params["start"] == 0
    assert kwargs["cost_class"] is CostClass.FREE


def test_arxiv_field_prefixes_and_sorting():
    adapter = ArxivAdapter(settings())
    quoted = adapter.build_params(request('"algorithmic collusion"'))
    assert quoted["search_query"] == '"algorithmic collusion"'
    boolean = adapter.build_params(request('collusion AND banking'))
    assert boolean["search_query"] == "collusion AND banking"
    assert adapter.build_params(request("", title="Robust Collusion"))["search_query"] == 'ti:"Robust Collusion"'
    assert adapter.build_params(request("", author="Harrington"))["search_query"] == 'au:"Harrington"'
    assert adapter.build_params(request("", subject="econ.GN"))["search_query"] == "cat:econ.GN"
    combined = adapter.build_params(request("collusion", author="Harrington"))["search_query"]
    assert combined == 'au:"Harrington" AND all:collusion'   # fields AND-combined, not dropped
    newest = adapter.build_params(request("x", sort="newest"))
    assert newest["sortBy"] == "submittedDate" and newest["sortOrder"] == "descending"


def test_arxiv_atom_parsing_from_fixture():
    gw, adapter = FakeGateway(bytes_payloads=[ARXIV_ATOM]), ArxivAdapter(settings())
    response = adapter.search(gw, request('"algorithmic collusion"'))
    assert response.status == "OK" and response.total_available == 57
    assert response.count == 2                                  # the id-less entry is dropped
    paper = response.records[0]
    assert paper.external_ids["arxiv"] == "1802.08061v1"
    assert paper.title.startswith("Algorithmic Collusion in Cournot")
    assert paper.year == 2018 and paper.published_on == "2018-02-22"
    assert paper.authors == ["Chen-Wei Lee", "Yuancheng Xu"]
    assert paper.subject_area == "econ.GN"
    assert paper.doi == "10.3905/jpm.2020.1.012"               # arxiv:doi honoured
    assert paper.kind is SourceKind.SCHOLARLY_PUBLICATION
    assert paper.source_type is SourceType.PREPRINT
    assert paper.peer_reviewed is False
    assert "not peer reviewed by default" in paper.peer_review_basis
    assert paper.access is RetrievalAccess.FULL_TEXT_OPEN
    assert paper.fulltext_url == "https://arxiv.org/pdf/1802.08061v1"
    assert paper.key == "doi:10.3905/jpm.2020.1.012"       # DOI outranks the arXiv id
    legacy = response.records[1]
    assert legacy.external_ids["arxiv"] == "math.GT/0309136v1"
    # the shared dedupe_key only recognises modern arXiv ids and this record carries no DOI,
    # so it falls back to the title hash; that is the contract's behaviour, not a defect here
    assert legacy.key.startswith("title:")


def test_arxiv_survives_malformed_xml():
    gw, adapter = FakeGateway(bytes_payloads=[b"<feed><unclosed>", b"", b"not xml at all"]), ArxivAdapter()
    for payload in (b"<feed><unclosed>", b"", b"not xml at all"):
        gw.bytes_payloads = [payload]
        response = adapter.search(gw, request("x"))
        assert response.records == [] and response.status == "EMPTY"


def test_arxiv_reports_truncation_and_raises_on_unavailable():
    adapter = ArxivAdapter(settings())
    gw = FakeGateway(bytes_payloads=[ARXIV_ATOM])
    assert "arXiv reports 57 matches" in adapter.search(gw, request("collusion")).access_limitations
    with pytest.raises(ProviderUnavailable):
        adapter.search(FakeGateway(bytes_payloads=[
            ProviderUnavailable("arxiv", "HTTP 503 for http://export.arxiv.org/api/query")]), request("x"))


def test_arxiv_rejects_non_arxiv_ids():
    adapter = ArxivAdapter(settings())
    assert adapter.arxiv_id_from_url("https://arxiv.org/abs/1802.08061v1") == "1802.08061v1"
    assert adapter.arxiv_id_from_url("https://arxiv.org/api/kMla2m3LSIS69coxSPogyOA0W7A") == ""
    assert adapter.arxiv_id_from_url("") == ""


# ========================================================================= SSRN


def test_ssrn_is_disabled_unless_the_operator_sets_the_env_flag(monkeypatch):
    monkeypatch.delenv("LRP_ENABLE_SSRN", raising=False)
    monkeypatch.delenv("LEXFORGE_ENABLE_SSRN", raising=False)
    adapter = SsrnAdapter(settings(enable_ssrn=True))
    assert adapter.is_enabled() is False, "the settings field alone must not enable a keyless provider"
    assert "no public API" in adapter.availability_note()
    monkeypatch.setenv("LRP_ENABLE_SSRN", "1")
    assert adapter.is_enabled() is True


def test_ssrn_still_reads_the_pre_rename_env_name(monkeypatch):
    """An existing .env written before the rename keeps working."""
    monkeypatch.delenv("LRP_ENABLE_SSRN", raising=False)
    monkeypatch.setenv("LEXFORGE_ENABLE_SSRN", "1")
    assert SsrnAdapter(settings()).is_enabled() is True


def test_ssrn_search_makes_no_request_and_reports_unavailable():
    gw, adapter = FakeGateway([]), SsrnAdapter(settings())
    response = adapter.search(gw, request("algorithmic collusion India"))
    assert gw.calls == []                                    # nothing invented, nothing fetched
    assert response.status == "UNAVAILABLE" and response.records == []
    assert "no free public API" in response.access_limitations
    assert "from_bibliographic_html" in response.access_limitations
    assert adapter.cost_class is CostClass.FREE


SSRN_HTML = """<html><head>
<title>Algorithmic Cartels Under Indian Competition Law :: SSRN</title>
<meta name="citation_title" content="Algorithmic Cartels Under Indian Competition Law"/>
<meta name="citation_author" content="Mehta, Aditya"/>
<meta name="citation_author" content="Rao, Shalini"/>
<meta name="citation_online_date" content="2023/04/11"/>
<meta name="citation_keywords" content="competition law; collusion; algorithmic pricing; CCI"/>
<meta name="citation_doi" content="10.2139/ssrn.4412345"/>
<meta name="citation_pdf_url" content="https://papers.ssrn.com/sol3/Delivery.cfm?abstractid=4412345"/>
<meta name="description" content="This paper asks whether the Competition Act, 2002 reaches
concerted practices implemented purely by pricing algorithms."/>
</head><body>
<h1>Algorithmic Cartels Under Indian Competition Law</h1>
<p>Posted 11 Apr 2023</p><p>Number of pages: 34</p><p>218 Downloads</p>
</body></html>"""

SSRN_JOURNAL_HTML = """<html><head>
<meta name="citation_title" content="Hub-and-Spoke Cartels after the Card Surcharges Case"/>
<meta name="citation_journal_title" content="National Law School Journal"/>
<meta name="citation_firstpage" content="12"/>
</head><body><p>Number of pages: 8</p></body></html>"""


def test_ssrn_parses_researcher_supplied_abstract_page():
    adapter = SsrnAdapter(settings())
    record = adapter.from_bibliographic_html(
        SSRN_HTML, "https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4412345")
    assert record is not None
    assert record.title == "Algorithmic Cartels Under Indian Competition Law"
    assert record.external_ids["ssrn"] == "4412345"
    assert record.doi == "10.2139/ssrn.4412345"
    assert record.year == 2023 and record.published_on == "2023-04-11"
    assert record.authors == ["Mehta, Aditya", "Rao, Shalini"]
    assert "whether the Competition Act, 2002 reaches" in record.abstract
    assert record.subject_area == "competition law; collusion; algorithmic pricing; CCI"
    assert record.fulltext_url.startswith("https://papers.ssrn.com/sol3/Delivery.cfm")
    assert record.source_type is SourceType.WORKING_PAPER
    assert record.access is RetrievalAccess.FULL_TEXT_FREE_REGISTERED   # account, not paywall
    assert record.peer_reviewed is False
    assert "working-paper" in record.peer_review_basis
    assert record.external_ids["page_count"] == "34"
    assert record.external_ids["ssrn_downloads"] == "218"
    assert record.key == "doi:10.2139/ssrn.4412345"
    assert record.provider == "ssrn" and record.cost_class is CostClass.FREE


def test_ssrn_journal_reference_leaves_peer_review_unverified():
    record = SsrnAdapter(settings()).from_bibliographic_html(SSRN_JOURNAL_HTML, "")
    assert record.peer_reviewed is None and record.venue == "National Law School Journal"
    assert record.source_type is SourceType.ACADEMIC_ARTICLE
    assert record.doi == "" and record.access is RetrievalAccess.FULL_TEXT_FREE_REGISTERED
    assert record.key.startswith("title:")


def test_ssrn_returns_nothing_for_pages_without_a_title():
    adapter = SsrnAdapter(settings())
    assert adapter.from_bibliographic_html("", "https://papers.ssrn.com/x") is None
    assert adapter.from_bibliographic_html("<html><body><p>oops</p></body></html>", "") is None


def test_ssrn_abstract_id_extraction_and_doi_rejection():
    adapter = SsrnAdapter(settings())
    assert adapter.abstract_id_from_url("https://papers.ssrn.com/sol3/papers.cfm?abstract_id=3733743") == "3733743"
    assert adapter.abstract_id_from_url("https://ssrn.com/abstract=4412345") == "4412345"
    assert adapter.abstract_id_from_url("https://www.ssrn.com/") == ""
    junk = SSRN_HTML.replace('content="10.2139/ssrn.4412345"', 'content="10.nonsense/x"')
    record = adapter.from_bibliographic_html(junk, "https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4412345")
    assert record.doi == "" and record.external_ids["invalid_doi"] == "10.nonsense/x"


# =============================================================== Internet Archive

IA_SEARCH_FIXTURE = {
    "responseHeader": {"status": 0, "params": {"query": "text:algorithmic collusion", "rows": 2}},
    "response": {
        "numFound": 9, "start": 0,
        "docs": [
            {"identifier": "algorithmiccollusion0000esch", "title": "Algorithmic Collusion",
             "creator": "Eschenbaum, Nicolas", "year": "2022", "mediatype": "texts",
             "publisher": "Oxford University Press", "language": "eng",
             "description": "Study of concerted practices by shared pricing algorithms.",
             "subject": ["Competition law", "Law and economics"],
             "licenseurl": "https://creativecommons.org/publicdomain/mark/1.0/",
             "downloads": 4312, "collection": ["americana"]},
            {"identifier": "rbiannualreport2023", "title": "RBI Annual Report 2022-23",
             "creator": ["Reserve Bank of India"], "year": "2023", "mediatype": "texts",
             "collection": ["printdisabled", "inlibrary"], "access-restricted-item": "true",
             "downloads": 91, "subject": "central banking; India"},
            {"title": "No identifier, skipped"},
        ],
    },
}
IA_METADATA_FIXTURE = {
    "server": "ia801407.us.archive.org", "dir": "/22/items/algorithmiccollusion0000esch",
    "unique": "8f8a4b1d", "files_count": 6,
    "metadata": {"identifier": "algorithmiccollusion0000esch", "title": "Algorithmic Collusion",
                 "mediatype": "texts", "collection": ["americana"]},
    "files": [
        {"name": "algorithmiccollusion0000esch.pdf", "format": "Text PDF", "size": "14328411"},
        {"name": "algorithmiccollusion0000esch_djvu.txt", "format": "Text", "size": "402113"},
        {"name": "algorithmiccollusion0000eschJB.pdf", "format": "JB2 PDF", "size": "999"},
        {"name": "__ia.tar.gz", "format": "Metadata", "source": "original"},
    ],
}
IA_LENDING_METADATA = {
    "server": "ia903108.us.archive.org",
    "metadata": {"identifier": "rbiannualreport2023", "collection": ["lendinglibrary"],
                 "access-restricted-item": "true"},
    "files": [{"name": "rbiannualreport2023_lending_pdf.pdf", "format": "Text PDF"}],
}


def test_internet_archive_advancedsearch_params():
    gw, adapter = FakeGateway([IA_SEARCH_FIXTURE]), InternetArchiveAdapter(settings())
    adapter.search(gw, request('"algorithmic collusion"', year_from=2019, open_access_only=True))
    url, kwargs = gw.json_calls[0][1], gw.json_calls[0][2]
    assert url == "https://archive.org/advancedsearch.php"
    params = kwargs["params"]
    assert params["output"] == "json" and params["rows"] == 5 and params["page"] == 1
    assert 'description:("algorithmic collusion") OR title:("algorithmic collusion")' in params["q"]
    assert "year:[2019 TO 2100]" in params["q"]
    assert "licenseurl:*" in params["q"]
    assert params["fl[]"][:2] == ["identifier", "title"]
    assert params["sort[]"] == ["score desc"]


def test_internet_archive_record_mapping_and_restriction_flags():
    gw, adapter = FakeGateway([IA_SEARCH_FIXTURE]), InternetArchiveAdapter(settings())
    response = adapter.search(gw, request("algorithmic collusion"))
    assert response.count == 2 and response.total_available == 9
    open_item, restricted = response.records
    assert open_item.external_ids["identifier"] == "algorithmiccollusion0000esch"
    assert open_item.landing_url == "https://archive.org/details/algorithmiccollusion0000esch"
    assert open_item.access is RetrievalAccess.FULL_TEXT_OPEN      # public-domain mark licence
    assert open_item.peer_reviewed is None and "no peer-review statement" in open_item.peer_review_basis
    assert open_item.source_type is SourceType.BOOK
    assert restricted.access is RetrievalAccess.PAYWALLED          # lending item: stop here
    assert restricted.fulltext_url == ""
    assert restricted.authors == ["Reserve Bank of India"]
    assert "2 of 2 records" not in response.access_limitations
    assert "1 of 2 records on this page are access-restricted" in response.access_limitations


def test_internet_archive_resolve_text_file_finds_readable_files():
    adapter = InternetArchiveAdapter(settings())
    record = adapter.to_record(IA_SEARCH_FIXTURE["response"]["docs"][0])
    gw = FakeGateway([IA_METADATA_FIXTURE])
    access, links = adapter.resolve_text_file(gw, record)
    assert gw.json_calls[0][1] == "https://archive.org/metadata/algorithmiccollusion0000esch"
    assert access is RetrievalAccess.FULL_TEXT_OPEN
    assert links == [
        "https://archive.org/download/algorithmiccollusion0000esch/algorithmiccollusion0000esch.pdf",
        "https://archive.org/download/algorithmiccollusion0000esch/algorithmiccollusion0000esch_djvu.txt",
    ]


def test_internet_archive_never_reaches_past_a_lending_restriction():
    adapter = InternetArchiveAdapter(settings())
    record = adapter.to_record(IA_SEARCH_FIXTURE["response"]["docs"][1])   # already PAYWALLED
    gw = FakeGateway([])                                                   # no payload available
    assert adapter.resolve_text_file(gw, record) == (RetrievalAccess.PAYWALLED, [])
    assert gw.calls == []                                                  # zero further requests
    # and a metadata response that reports a lending collection stops us too
    open_record = adapter.to_record(IA_SEARCH_FIXTURE["response"]["docs"][0])
    gw2 = FakeGateway([IA_LENDING_METADATA])
    assert adapter.resolve_text_file(gw2, open_record) == (RetrievalAccess.PAYWALLED, [])


def test_is_access_restricted_covers_lending_collections():
    assert is_access_restricted({"access-restricted-item": "true"})
    assert is_access_restricted({"collection": ["printdisabled"]})
    assert is_access_restricted({"collection": "lendinglibrary"})
    assert not is_access_restricted({"collection": ["americana"], "title": "x"})
    assert not is_access_restricted({})


def test_internet_archive_malformed_and_unreachable():
    adapter = InternetArchiveAdapter(settings())
    gw = FakeGateway([{"response": {"docs": [{"no": "fields"}, None,
                                             IA_SEARCH_FIXTURE["response"]["docs"][0]]}}])
    assert adapter.search(gw, request("collusion")).count == 1
    with pytest.raises(ProviderUnavailable):
        adapter.search(FakeGateway([ProviderUnavailable("internet_archive",
                                                       "HTTP 429 for https://archive.org/advancedsearch.php")]),
                       request("collusion"))


# ======================================================================= registry

SCHOLARLY_IDS = ["openalex", "crossref", "doaj", "semantic_scholar", "arxiv",
                 "internet_archive", "ssrn"]
LEGAL_IDS = {"india_code", "e_gazette", "rbi", "sebi", "ibbi", "mca", "meity",
             "supreme_court", "high_court", "eur_lex", "sso_legislation", "mas",
             "courtlistener"}
#: Zotero is the researcher's own library, so it is neither a scholarly index nor a legal portal.
#: It is listed apart to keep the two sets above meaning what their names say.
LIBRARY_IDS = {"zotero"}


def test_registry_order_lookup_and_capabilities():
    ids = [a.id for a in all_adapters(settings())]
    assert ids[:len(SCHOLARLY_IDS)] == SCHOLARLY_IDS
    assert set(ids[len(SCHOLARLY_IDS):]) == LEGAL_IDS | LIBRARY_IDS
    assert get_adapter("OpenAlex", settings()) is not None
    assert get_adapter("openalex", settings()).id == "openalex"
    assert get_adapter("no-such-provider", settings()) is None
    assert [a.id for a in enabled_adapters(settings(), "citation_discovery")] == [
        "openalex", "crossref", "semantic_scholar"]
    assert "ssrn" not in [a.id for a in enabled_adapters(settings())]


def test_registry_contains_no_paid_adapters():
    # LOCAL and HUMAN belong to the same invariant: a Zotero read touches the researcher's own
    # library and a human gate bills nobody. What must never appear is a class that can spend money.
    for adapter in all_adapters(settings()):
        assert adapter.cost_class in (CostClass.FREE, CostClass.FREE_KEY_REQUIRED,
                                      CostClass.LOCAL, CostClass.HUMAN)
        assert adapter.cost_class is not CostClass.PAID
        assert adapter.cost_class is not CostClass.OPTIONAL_PAID


def test_provider_status_rows_are_ui_ready():
    rows = provider_status(settings())
    assert len(rows) == len(all_adapters(settings()))
    by_id = {r["id"]: r for r in rows}
    assert by_id["ssrn"]["enabled"] is False
    assert by_id["openalex"]["enabled"] is True
    assert by_id["openalex"]["cost_class"] == "FREE"
    assert by_id["semantic_scholar"]["cost_class"] == "FREE_KEY_REQUIRED"
    assert by_id["crossref"]["min_interval_ms"] == 500
    assert all(isinstance(r["capabilities"], list) for r in rows)
    assert by_id["openalex"]["capabilities"] == sorted(
        ["keyword_search", "title_search", "author_search", "doi_lookup",
         "citation_discovery", "related_papers"])
    assert by_id["ssrn"]["capabilities"] == []      # SSRN claims no capability at all
    assert all(r["provider_id"] for r in rows)


def test_offline_mode_disables_everything():
    assert enabled_adapters(settings(offline_mode=True)) == []


# ================================================================= dedupe across providers


def test_merge_records_collapses_the_same_work_from_two_providers():
    openalex = OpenAlexAdapter(settings()).to_record(OPENALEX_FIXTURE["results"][1])
    crossref = CrossrefAdapter(settings()).to_record({
        "DOI": "10.5555/ijpl.2021.0042", "type": "journal-article",
        "title": ["Tacit Collusion in Banking Oligopolies"],
        "container-title": ["Journal of Banking Regulation"],
        "is-referenced-by-count": 3, "issued": {"date-parts": [[2021]]},
    })
    assert openalex.key == crossref.key
    merged = merge_records([openalex, CrossrefAdapter(settings()).to_record(
        {**crossref.raw, "abstract": "<jats:p>Abstract from Crossref.</jats:p>"})])
    assert len(merged) == 1 and merged[0].abstract.startswith("Abstract from Crossref.")
    assert merged[0].external_ids["openalex"] == "W3012345678"
    # a title-only match still dedupes when no DOI is present
    a = OpenAlexAdapter(settings()).to_record({"id": "https://openalex.org/W1", "title": "Same Work"})
    b = CrossrefAdapter(settings()).to_record({"title": ["Same Work!"]})
    assert a.key == b.key and len(merge_records([a, b])) == 1
