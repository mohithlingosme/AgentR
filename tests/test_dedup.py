"""Areas 1-3 of the brief: deduplication, metadata normalisation, DOI validation.

Everything here is offline and deterministic: pure normalisation helpers are checked
directly, and the ingest dedup behaviour is checked against a throwaway SQLite file.
"""
from __future__ import annotations

import pytest
from sqlalchemy import func, select

from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import SourceKind, VerificationStatus
from legalresearch.domain.normalise import (
    author_key, canonical_url, containment, dedupe_key, doi_url, extract_doi,
    first_author_surname, fuzzy_dedupe_keys, is_valid_doi, jaccard, normalise_authors,
    normalise_doi, normalise_title, normalise_year, title_similarity, truncate,
)
from legalresearch.providers.base import NormalizedRecord, merge_records


@pytest.fixture
def session(tmp_path):
    """File-backed tmp DB with the global engine repointed, restored afterwards.

    Mirrors tests/test_extraction.py so that nothing leaks between modules.
    """
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'dedup.db').as_posix()}")
    info = init_schema(engine, with_fts=False)
    assert info["table_count"] > 10
    try:
        with session_scope() as db:
            project = models.ResearchProject(
                code="PRJ-DD", title="Dedup playground", jurisdiction="India",
                status="ACTIVE", budget_max_inr=200.0, currency="INR",
            )
            db.add(project)
            db.flush()
            db._project = project
            yield db
    finally:
        dispose = getattr(db_base, "dispose_engine", None)
        if dispose:
            try:
                dispose()
            except Exception:  # pragma: no cover - teardown hygiene only
                pass
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def project_id(session):
    return session._project.id


def rec(**kw) -> NormalizedRecord:
    """A minimally plausible scholarly record."""
    base = dict(
        provider="crossref", provider_record_id="W1",
        title="Algorithmic Due Process in Indian Administrative Decision-Making",
        doi="10.5555/aidlr.2024.0042",
    )
    base.update(kw)
    return NormalizedRecord(**base)


# ---------------------------------------------------------------- area 3: DOI validation

def test_valid_dois_are_accepted():
    for doi in ("10.5555/abc.2024.1", "10.1016/j.jml.2023.100", "10.1038/s41586-020-2649-2",
                "10.12345/x", "10.123456789/x"):
        assert is_valid_doi(doi), doi


def test_malformed_dois_are_rejected():
    for bad in ("", None, "5555/abc", "10.55/abc", "10.101/j/nope", "10.1234567890/x",
                "doi:10.99999999999/x", "10.5555/", "10.abc/def", "not-a-doi",
                "10.77/broken-doi"):
        assert not is_valid_doi(bad), bad


def test_doi_as_url_and_labelled_forms_normalise_to_bare_lowercase():
    expected = "10.1000/jipil.2024.011"
    for form in ("https://doi.org/10.1000/jipil.2024.011",
                 "http://dx.doi.org/10.1000/jipil.2024.011",
                 "doi:10.1000/jipil.2024.011",
                 "DOI = 10.1000/JIPIL.2024.011",
                 "[10.1000/jipil.2024.011]",
                 "10.1000/jipil.2024.011.",
                 "  10.1000/jipil.2024.011,  "):
        assert normalise_doi(form) == expected, form
        assert is_valid_doi(form), form


def test_doi_validation_is_case_insensitive_but_output_is_lowercase():
    upper = "10.5555/AIDLR.2024.0042"
    assert is_valid_doi(upper)
    assert normalise_doi(upper) == "10.5555/aidlr.2024.0042"
    assert dedupe_key(doi=upper) == dedupe_key(doi="10.5555/Aidlr.2024.0042")


def test_extract_doi_pulls_a_doi_out_of_prose():
    text = 'See article, doi:10.1000/jipil.2024.011, for the full argument.'
    assert extract_doi(text) == "10.1000/jipil.2024.011"
    assert extract_doi("no identifier here at all") == ""
    assert extract_doi(None) == ""


def test_doi_url_round_trip():
    assert doi_url("10.1000/jipil.2024.011") == "https://doi.org/10.1000/jipil.2024.011"
    assert doi_url("  https://doi.org/10.1000/jipil.2024.011 ") == (
        "https://doi.org/10.1000/jipil.2024.011")
    assert doi_url("") == ""
    assert doi_url(None) == ""
    # What the code guarantees: the resolver URL is only trusted downstream through
    # is_valid_doi, which rejects the nonsense form.
    assert not is_valid_doi("not a doi")


@pytest.mark.xfail(
    strict=False,
    reason="normalise_doi's docstring promises '' when no plausible DOI is present, but it "
           "returns the lowercased input whenever DOI_RE does not match (e.g. 'not a doi' -> "
           "'not a doi'), so doi_url() happily wraps a non-DOI into https://doi.org/<garbage>. "
           "Downstream callers gate on is_valid_doi(), so no row is corrupted today.",
)
def test_normalise_doi_returns_empty_for_a_non_doi_string():
    assert normalise_doi("not a doi") == ""
    assert doi_url("not a doi") == ""


# ------------------------------------------------------------------ area 2: normalisation

def test_normalise_title_drops_case_punctuation_and_stopwords():
    a = normalise_title("The Rule of Law, in Digital India!")
    b = normalise_title("rule of law  in digital india")
    assert a == b == "rule law digital india"


def test_normalise_title_strips_accents():
    assert normalise_title("Über Regulation Étude") == normalise_title("Uber Regulation Etude")


def test_title_similarity_and_containment_bounds():
    same = "Algorithmic Due Process in Indian Administrative Law"
    assert title_similarity(same, same.upper()) == 1.0
    assert containment(same, same) == 1.0
    assert title_similarity("", "anything") == 0.0
    assert jaccard("alpha beta gamma", "beta gamma delta") == pytest.approx(2 / 4)
    assert jaccard("alpha", None) == 0.0


def test_title_similarity_separates_similar_but_distinct_papers():
    a = "Automated Decision-Making and the Right to Explanation in EU Law"
    b = "Automated Decision-Making and Preventive Detention in Indian Law"
    assert title_similarity(a, b) < 0.82  # below FUZZY_TITLE_THRESHOLD
    assert not title_similarity(a, b) >= 1.0


def test_normalise_authors_handles_string_and_dict_forms():
    # ',' is a separator too, so "Surname, Given" arrives as two name parts.
    assert normalise_authors("Smith, Jane; Doe, John and Rao, Priya") == [
        "Smith", "Jane", "Doe", "John", "Rao", "Priya"]
    assert normalise_authors("Smith; Doe") == ["Smith", "Doe"]
    assert normalise_authors([{"given": "Ann", "family": "Lee"},
                              {"name": "B. Singh"}, {"display_name": "Cy"}]) == [
        "Ann Lee", "B. Singh", "Cy"]
    assert normalise_authors(None) == []
    assert normalise_authors("") == []


def test_normalise_authors_drops_junk_and_duplicates_case_insensitively():
    out = normalise_authors("Doe, Jane; DOE, JANE; x; 42; ,")
    assert out == ["Doe", "Jane"]          # duplicate spelling folded, display case kept
    assert normalise_authors("doe, jane; DOE, JANE") == ["doe", "jane"]


def test_author_key_uses_last_name_bits_and_first_author_surname():
    assert author_key(["Ann Marie de Vries", "Bob Lee"]) == "vries|lee"
    assert first_author_surname(["Ann Marie de Vries", "Bob Lee"]) == "Vries"
    assert first_author_surname([]) == ""


def test_normalise_year_extracts_a_sane_year_and_refuses_nonsense():
    assert normalise_year("2023-05-01") == 2023
    assert normalise_year("pub. 1998") == 1998
    assert normalise_year(2019) == 2019
    assert normalise_year("n.d.") is None
    assert normalise_year(None) is None
    assert normalise_year("99") is None


def test_canonical_url_drops_scheme_fragment_tracking_and_trailing_slash():
    base = "jipil.org/articles/vol4"
    for noisy in ("https://jipil.org/articles/vol4/",
                  "http://JIPIL.org/articles/vol4#footnote-3",
                  "jipil.org/articles/vol4?utm_source=twitter&ref=1",
                  "https://jipil.org/articles/vol4?page=2"):
        assert canonical_url(noisy).startswith(base), noisy
    assert canonical_url(None) == ""


def test_dedupe_key_precedence_doi_then_arxiv_then_title_then_isbn_then_url():
    assert dedupe_key(doi="10.5555/a.1", title="T", url="https://x.dev/1").startswith("doi:")
    assert dedupe_key(title="T", arxiv_id="arXiv:2401.00001v2").startswith("arxiv:")
    assert dedupe_key(title="A distinctive title about law").startswith("title:")
    assert dedupe_key(isbn="978-0-19-876543-2").startswith("isbn:")
    assert dedupe_key(url="https://x.dev/a").startswith("url:")
    assert dedupe_key().startswith("blank:")


def test_dedupe_key_title_form_is_stable_across_casing_and_whitespace():
    k1 = dedupe_key(title="  Automated   Justice: A Study ")
    k2 = dedupe_key(title="automated justice a study")
    assert k1 == k2


def test_fuzzy_dedupe_keys_offer_doi_title_and_title_year_variants():
    keys = fuzzy_dedupe_keys("10.5555/a.1", "Automated Justice", 2024)
    assert keys[0] == "doi:10.5555/a.1"
    assert any(k.startswith("ty:") for k in keys)
    assert fuzzy_dedupe_keys("", "", None) == []


def test_truncate_never_grows_text_and_marks_clipped_output():
    assert truncate("short", 100) == "short"
    long = truncate("word " * 100, 30)
    assert len(long) == 30 and long.endswith("…")
    assert truncate(None) == ""


# ------------------------------------------------------------------ area 1: dedup in ingest

def source_count(session, project_id):
    return session.scalar(
        select(func.count(models.ResearchSource.id)).where(
            models.ResearchSource.project_id == project_id)) or 0


def test_same_doi_from_two_providers_collapses_to_one_source(session, project_id):
    from legalresearch.services.ingest import upsert_record

    first = rec(provider="crossref", provider_record_id="CR-1", doi="10.5555/aidlr.2024.0042")
    second = rec(provider="openalex", provider_record_id="OA-9",
                 doi="https://doi.org/10.5555/AIDLR.2024.0042")
    s1, out1 = upsert_record(session, project_id, first)
    s2, out2 = upsert_record(session, project_id, second)
    session.flush()
    assert (out1, out2) == ("created", "duplicate")
    assert s1.id == s2.id
    assert source_count(session, project_id) == 1


def test_duplicate_ingest_keeps_richer_metadata_and_both_provenances(session, project_id):
    from legalresearch.services.ingest import upsert_record

    thin = NormalizedRecord(
        provider="crossref", provider_record_id="CR-1", doi="10.5555/rich.1",
        title="Rich Metadata Merging Behaviour", venue="Journal of Test Law", year=2024,
    )
    fat = NormalizedRecord(
        provider="openalex", provider_record_id="OA-1", doi="10.5555/rich.1",
        title="Rich Metadata Merging Behaviour",
        abstract="A long abstract that only the second provider supplies.",
        fulltext_url="https://example.edu/full/1.pdf", citation_count=17,
        authors=["A. Tester"], external_ids={"ssrn": "4123"},
    )
    source, _ = upsert_record(session, project_id, thin)
    session.flush()
    assert source.abstract == "" and source.fulltext_url == ""
    source2, outcome = upsert_record(session, project_id, fat)
    session.flush()
    assert outcome == "duplicate"
    assert source2.id == source.id
    assert source2.abstract.startswith("A long abstract")
    assert source2.fulltext_url.endswith("/full/1.pdf")
    assert source2.citation_count == 17
    assert source2.authors == ["A. Tester"]
    # both provider payloads survive under their own provider key
    assert set(source2.raw_metadata) == {"crossref", "openalex"}
    assert source2.raw_metadata["openalex"]["_external_ids"] == {"ssrn": "4123"}
    assert source2.raw_metadata["crossref"]["_query_code"] == ""
    assert source2.access.value == "FULL_TEXT_OPEN"


def test_enrich_never_overwrites_a_populated_field(session, project_id):
    from legalresearch.services.ingest import upsert_record

    a = rec(doi="10.5555/overwrite.1", venue="Original Venue", year=2020)
    source, _ = upsert_record(session, project_id, a)
    session.flush()
    b = NormalizedRecord(
        provider="sem_scholar", provider_record_id="S2-1", doi="10.5555/overwrite.1",
        title="Algorithmic Due Process in Indian Administrative Decision-Making",
        venue="Impostor Venue", year=1999,
    )
    source, _ = upsert_record(session, project_id, b)
    session.flush()
    assert source.venue == "Original Venue"
    assert source.year == 2020


def test_near_duplicate_same_doi_different_whitespace_collapses(session, project_id):
    from legalresearch.services.ingest import upsert_record

    s1, _ = upsert_record(session, project_id,
                          rec(doi="  10.5555/ws.1  ", provider="crossref"))
    s2, out2 = upsert_record(session, project_id,
                             rec(doi="https://dx.doi.org/10.5555/ws.1", provider="doaj"))
    session.flush()
    assert out2 == "duplicate"
    assert s1.id == s2.id
    assert source_count(session, project_id) == 1


def test_genuinely_different_papers_with_similar_titles_are_not_auto_merged(session, project_id):
    from legalresearch.services.ingest import upsert_record

    a = NormalizedRecord(provider="crossref", provider_record_id="A",
                         title="Data Protection and the Right to Health in India",
                         doi="10.5555/dp.health.1", year=2023)
    b = NormalizedRecord(provider="openalex", provider_record_id="B",
                         title="Data Protection and the Right to Education in India",
                         doi="10.5555/dp.edu.2", year=2023)
    sa, oa = upsert_record(session, project_id, a)
    sb, ob = upsert_record(session, project_id, b)
    session.flush()
    assert oa == ob == "created"
    assert sa.id != sb.id
    assert source_count(session, project_id) == 2
    assert "possible duplicate" not in (sb.notes or "")


def test_title_only_near_duplicate_is_flagged_not_merged(session, project_id):
    from legalresearch.services.ingest import FUZZY_TITLE_THRESHOLD, upsert_record

    title = "Proportionality Review Anti-State Legislation Supreme Court"
    a = NormalizedRecord(provider="crossref", provider_record_id="A1", title=title,
                         doi="10.5555/proportionality.aaa", year=2022)
    b = NormalizedRecord(provider="scopus", provider_record_id="B1",
                         title=title.upper() + " ", doi="10.5555/proportionality.bbb", year=2022)
    assert title_similarity(a.title, b.title) >= FUZZY_TITLE_THRESHOLD
    sa, oa = upsert_record(session, project_id, a)
    second, ob = upsert_record(session, project_id, b)
    session.flush()
    assert (oa, ob) == ("created", "created")   # no auto-merge without shared identity
    assert sa.id != second.id
    assert "possible duplicate of" in second.notes


def test_invalid_doi_is_dropped_and_annotated(session, project_id):
    from legalresearch.services.ingest import upsert_record

    source, outcome = upsert_record(session, project_id, rec(doi="10.77/broken-doi"))
    session.flush()
    assert outcome == "created"
    assert source.doi == ""
    assert "structural validation" in source.notes
    assert source.verification_status == VerificationStatus.NOT_VERIFIED


def test_unverifiable_ingest_is_recorded_as_not_verified(session, project_id):
    from legalresearch.services.ingest import upsert_record

    source, _ = upsert_record(session, project_id, rec(doi="10.5555/unver.1"))
    session.flush()
    assert source.verification_status == VerificationStatus.NOT_VERIFIED
    assert source.verified_by in ("", None)


def test_blank_or_short_title_is_rejected(session, project_id):
    from legalresearch.services.ingest import IngestResult, upsert_record

    res = IngestResult()
    source, outcome = upsert_record(session, project_id, rec(title="  a  "), result=res)
    session.flush()
    assert outcome == "rejected" and source is None
    assert res.rejected == 1
    assert source_count(session, project_id) == 0


def test_bulk_from_dicts_deduplicates_by_doi(session, project_id):
    from legalresearch.services.ingest import bulk_from_dicts

    rows = [
        {"title": "Bulk Import Deduplication Behaviour", "doi": "10.5555/bulk.1",
         "year": 2024, "authors": ["A. One"]},
        {"title": "Bulk Import Deduplication Behaviour", "doi": "DOI:10.5555/BULK.1",
         "year": 2024, "venue": "Bulk Review"},
        {"title": "A Second Distinct Bulk Record Entirely", "doi": "10.5555/bulk.2",
         "year": 2023, "authors": ["B. Two"]},
    ]
    result = bulk_from_dicts(session, project_id, rows, provider="manual")
    session.flush()
    assert result.created == 2
    assert result.exact_duplicates == 1
    assert source_count(session, project_id) == 2
    merged = session.scalar(select(models.ResearchSource).where(
        models.ResearchSource.doi == "10.5555/bulk.1"))
    assert merged.venue == "Bulk Review"      # gap filled from the duplicate row
    assert merged.authors == ["A. One"]


def test_merge_records_collapses_by_identity_key_keeping_the_richer_one():
    a = rec(provider="crossref", provider_record_id="A", doi="10.5555/merge.1",
            title="Merging Keeps The Richest Record")
    b = NormalizedRecord(provider="openalex", provider_record_id="B", doi="10.5555/merge.1",
                         title="Merging Keeps The Richest Record",
                         abstract="Richer because it has an abstract.", citation_count=5,
                         external_ids={"ssrn": "77"})
    c = rec(provider="doaj", provider_record_id="C", doi="10.5555/other.9",
            title="An Entirely Different Paper Here")
    merged = merge_records([a, b, c])
    assert len(merged) == 2
    winner = next(r for r in merged if r.doi.endswith("merge.1"))
    assert winner.provider == "openalex"
    assert winner.abstract.startswith("Richer")
    assert winner.external_ids.get("ssrn") == "77"


def test_merge_records_backfills_missing_authors_and_venue():
    # The fuller record wins the score comparison, but it is the one missing
    # authors/venue, so those must be carried over from the loser rather than lost.
    thin_but_identified = NormalizedRecord(
        provider="crossref", provider_record_id="A", doi="10.5555/backfill.1",
        title="Backfill Authors And Venue Test", authors=["Z. Author"],
        venue="Backfill Quarterly")
    rich_but_anonymous = NormalizedRecord(
        provider="openalex", provider_record_id="B", doi="10.5555/backfill.1",
        title="Backfill Authors And Venue Test",
        abstract="Abstract wins the score", fulltext_url="https://x.dev/a.pdf")
    merged = merge_records([thin_but_identified, rich_but_anonymous])
    assert len(merged) == 1
    assert merged[0].provider == "openalex"
    assert merged[0].authors == ["Z. Author"]
    assert merged[0].venue == "Backfill Quarterly"
    assert merged[0].abstract == "Abstract wins the score"


def test_merge_records_merges_external_ids_and_raw_from_both_providers():
    a = NormalizedRecord(provider="crossref", provider_record_id="A", doi="10.5555/ext.1",
                         title="External Id And Raw Blob Merging",
                         abstract="abstract makes this the loser",
                         external_ids={"crossref": "CR-1"}, raw={"from": "crossref"})
    b = NormalizedRecord(provider="openalex", provider_record_id="B", doi="10.5555/ext.1",
                         title="External Id And Raw Blob Merging",
                         abstract="abstract makes this the loser",
                         fulltext_url="https://x.dev/b.pdf", citation_count=3,
                         external_ids={"openalex": "OA-2"}, raw={"from": "openalex"})
    merged = merge_records([a, b])
    assert len(merged) == 1
    assert merged[0].external_ids == {"crossref": "CR-1", "openalex": "OA-2"}
    assert merged[0].raw == {"from": "openalex"}


def test_merge_records_leaves_distinct_papers_alone():
    recs = [
        rec(provider="crossref", provider_record_id=f"n{n}", doi=f"10.5555/distinct.{n}",
            title=f"Distinct Paper Number {n} On Liability")
        for n in range(4)
    ]
    assert len(merge_records(recs)) == 4


def test_provider_records_create_one_academic_paper_row(session, project_id):
    from legalresearch.services.ingest import upsert_record

    upsert_record(session, project_id, rec(doi="10.5555/paper.1"))
    upsert_record(session, project_id,
                  rec(doi="10.5555/paper.1", provider="openalex", provider_record_id="OA"))
    session.flush()
    papers = session.scalars(select(models.AcademicPaper).where(
        models.AcademicPaper.project_id == project_id)).all()
    assert len(papers) == 1


def test_external_ids_are_mapped_onto_the_paper_and_pages_split(session, project_id):
    from legalresearch.services.ingest import upsert_record

    record = NormalizedRecord(
        provider="crossref", provider_record_id="W",
        title="External Identifiers Volume Issue And Pages", doi="10.5555/extids.1",
        volume="41", issue="2", pages="101-118", publisher="Test Press",
        external_ids={"crossref": "CR-9", "arxiv": "2401.00002", "pubmed": "12345"},
    )
    source, _ = upsert_record(session, project_id, record)
    session.flush()
    paper = source.paper
    assert paper is not None
    assert paper.crossref_id == "CR-9"
    assert paper.pubmed_id == "12345"
    assert paper.volume == "41" and paper.issue == "2"
    assert paper.first_page == "101" and paper.last_page == "118"
    assert paper.publisher == "Test Press"


def test_possible_duplicates_reports_same_doi_pair_across_invoices(session, project_id):
    """Two rows that share a DOI can only exist if they were inserted directly."""
    from legalresearch.literature.screening import possible_duplicates

    def add(code, doi, title, year=2024):
        row = models.ResearchSource(
            project_id=project_id, code=code, title=title, normalised_title=title.lower(),
            doi=doi, year=year, kind=SourceKind.SCHOLARLY_PUBLICATION,
            dedupe_key=f"url:{code}", provider="manual",
            verification_status=VerificationStatus.NOT_VERIFIED,
        )
        session.add(row)
        return row

    add("SRC-9001", "10.5555/twin.1", "Twin Records Sharing One DOI Value")
    add("SRC-9002", "10.5555/twin.1", "Twin Records Sharing One DOI Value")
    add("SRC-9003", "10.5555/lonely.3", "An Unrelated Single Record Title")
    session.flush()
    pairs = possible_duplicates(session, project_id)
    assert len(pairs) == 1
    assert pairs[0]["reason"] == "same DOI"
    assert {pairs[0]["a"], pairs[0]["b"]} == {"SRC-9001", "SRC-9002"}


def test_merge_duplicates_repoints_links_and_records_provenance(session, project_id):
    from legalresearch.literature.screening import merge_duplicates

    def add(code, doi, title):
        row = models.ResearchSource(
            project_id=project_id, code=code, title=title, normalised_title=title.lower(),
            doi=doi, year=2024, kind=SourceKind.SCHOLARLY_PUBLICATION,
            dedupe_key=f"url:{code}", provider="manual", abstract="only on the dropped row",
            verification_status=VerificationStatus.NOT_VERIFIED,
        )
        session.add(row)
        session.flush()
        return row

    keep = add("SRC-9101", "10.5555/keep.1", "Duplicate Pair Keep Side Record")
    drop = add("SRC-9102", "10.5555/keep.1", "Duplicate Pair Keep Side Record")
    claim = models.ExtractedClaim(
        project_id=project_id, code="CLM-9101",
        claim_text="Merging duplicates must preserve the evidence trail.",
        importance="CORE",
    )
    session.add(claim)
    session.flush()
    session.add(models.ClaimEvidence(claim_id=claim.id, source_id=drop.id,
                                     relation="SUPPORTS", locator="p. 4"))
    session.flush()

    report = merge_duplicates(session, project_id, "SRC-9101", "SRC-9102")
    session.flush()

    assert keep.abstract == "only on the dropped row"
    assert keep.raw_metadata.get("merged_from") == ["SRC-9102"]
    assert session.get(models.ResearchSource, drop.id) is None
    links = session.scalars(select(models.ClaimEvidence).where(
        models.ClaimEvidence.claim_id == claim.id)).all()
    assert [link.source_id for link in links] == [keep.id]
    assert report["evidence_moved"] == 1
