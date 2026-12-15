"""Journal discovery, legitimacy verification, shortlisting and submission packaging.

The one rule that shapes this whole package: a machine may *check* things and record what it
found, but it may not *conclude* that a journal is legitimate, indexed, or approved. Anything
it cannot reach through a free, machine-readable endpoint is stored as `NOT_CHECKED` with the
exact official page a human must open — never as a claim of indexing, and never as an absence
of indexing either.

Layout
------
`issn`       ISSN normalisation and the real mod-11 checksum, plus the corroborating Crossref
             and OpenAlex mirrors. No `issn_lookup_online` exists here because no free
             official ISSN endpoint could be verified (see the module docstring:
             issn.ie-online.com does not resolve, api.issn.org is 403 token-gated,
             portal.issn.org serves HTML only and disallows automated access).
`discovery`  OpenAlex `sources` + DOAJ journals harvesting, and 0–100 manuscript matching
             including APC affordability against the project budget.
`legitimacy` Title↔ISSN corroboration, per-index checks, APC statement reading, editorial
             board, peer review policy, author guidelines, red flags, and the aggregate
             `assess_legitimacy`, whose final verdicts are human-only.
`shortlist`  Ranking, submission-package writing, and the guards that make automatic
             submission impossible.

Nothing in this package submits a manuscript, uploads a file, pays a charge or emails an
editor. `legalresearch.journals.shortlist.refuse_auto_submission` raises `PermissionError`, and
`prepare_submission_package` routes to it if asked to transmit.
"""
from __future__ import annotations

from legalresearch.journals.discovery import (
    DOAJ_JOURNALS_SEARCH,
    MATCH_WEIGHTS,
    OPENALEX_SOURCES,
    RATE_BASIS,
    apc_inr_estimate,
    discover_journals,
    match_to_manuscript,
    parse_apc_amount,
    remaining_budget_inr,
    score_journal,
    topic_query_forms,
)
from legalresearch.journals.issn import (
    ADAPTER_STATUS,
    ISSN_ORG_SITE,
    ISSN_PORTAL_RESOURCE,
    crossref_journal_record,
    extract_issns,
    issn_check_digit,
    issn_lookup_corroborating,
    issn_portal_url,
    is_valid_issn,
    manual_check_instructions,
    normalise_issn,
    openalex_source_record,
)
from legalresearch.journals.legitimacy import (
    CARE_WORDING,
    FLAG_MEANING,
    MANUAL_CHECK_TARGETS,
    NOT_CHECKED,
    assess_legitimacy,
    check_apc,
    check_author_guidelines,
    check_editorial_board,
    check_indexing,
    check_issn_identity,
    check_peer_review_policy,
    manual_check_stub,
    red_flags,
)
from legalresearch.journals.shortlist import (
    NO_AUTO_SUBMISSION,
    PLACEHOLDER,
    anonymise_text,
    assert_not_submitted,
    prepare_submission_package,
    rank_shortlist,
    refuse_auto_submission,
)

__all__ = [
    # issn
    "ADAPTER_STATUS",
    "ISSN_ORG_SITE",
    "ISSN_PORTAL_RESOURCE",
    "crossref_journal_record",
    "extract_issns",
    "issn_check_digit",
    "issn_lookup_corroborating",
    "issn_portal_url",
    "is_valid_issn",
    "manual_check_instructions",
    "normalise_issn",
    "openalex_source_record",
    # discovery
    "DOAJ_JOURNALS_SEARCH",
    "MATCH_WEIGHTS",
    "OPENALEX_SOURCES",
    "RATE_BASIS",
    "apc_inr_estimate",
    "discover_journals",
    "match_to_manuscript",
    "parse_apc_amount",
    "remaining_budget_inr",
    "score_journal",
    "topic_query_forms",
    # legitimacy
    "CARE_WORDING",
    "FLAG_MEANING",
    "MANUAL_CHECK_TARGETS",
    "NOT_CHECKED",
    "assess_legitimacy",
    "check_apc",
    "check_author_guidelines",
    "check_editorial_board",
    "check_indexing",
    "check_issn_identity",
    "check_peer_review_policy",
    "manual_check_stub",
    "red_flags",
    # shortlist
    "NO_AUTO_SUBMISSION",
    "PLACEHOLDER",
    "anonymise_text",
    "assert_not_submitted",
    "prepare_submission_package",
    "rank_shortlist",
    "refuse_auto_submission",
]
