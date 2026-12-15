"""Citation formatting, bibliography assembly and integrity checking.

Public API
    format_source / format_authority_row  — OSCOLA, Bluebook, APA 7 or a custom template
    author_string                        — per-style author rendering
    build_bibliography / dedupe_bibliography / group_bibliography
    check_manuscript / check_bibliography_only / IntegrityReport

Hard rule carried through every function: missing metadata is reported as a
placeholder plus a gap entry, never filled in with something plausible.
"""
from __future__ import annotations

from legalresearch.citation.authors import author_string, in_text_authors, parse_person, parse_people
from legalresearch.citation.bibliography import (
    CATEGORY_ORDER, bibliography_stat, build_bibliography, category_of, dedupe_bibliography,
    group_bibliography,
)
from legalresearch.citation.checks import ISSUE_CODES, IntegrityReport, check_bibliography_only, check_manuscript
from legalresearch.citation.legal_refs import CaseCitation, build_case_citation, commencement_note
from legalresearch.citation.styles import (
    DEFAULT_TEMPLATE, SUPPORTED_STYLES, TEMPLATE_KEYS, CitationText, format_authority_row,
    format_source, normalise_style, record_from_source,
)

__all__ = [
    "CATEGORY_ORDER", "CaseCitation", "CitationText", "DEFAULT_TEMPLATE", "ISSUE_CODES",
    "IntegrityReport", "SUPPORTED_STYLES", "TEMPLATE_KEYS", "author_string",
    "bibliography_stat", "build_bibliography", "build_case_citation", "category_of",
    "check_bibliography_only", "check_manuscript", "commencement_note", "dedupe_bibliography",
    "format_authority_row", "format_source", "group_bibliography", "in_text_authors",
    "normalise_style", "parse_person", "parse_people", "record_from_source",
]
