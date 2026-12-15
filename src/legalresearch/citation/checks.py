"""The citation integrity checker.

`check_manuscript` reads the manuscript text, the evidence ledger and the legal
registers, and reports what a human must look at. It never edits anything: every
issue carries a location, a plain statement of what is wrong and a fix hint.

Issue codes
    MISSING_REFERENCE, UNREFERENCED_BIBLIOGRAPHY, DUPLICATE_BIBLIOGRAPHY, BAD_DOI,
    UNSUPPORTED_CLAIM, MISSING_PINPOINT, INCONSISTENT_CASE_NAME,
    INCORRECT_STATUTORY_CITATION, UNVERIFIED_AUTHORITY, STYLE_INCONSISTENCY
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.citation.bibliography import build_bibliography, dedupe_bibliography
from legalresearch.citation.checks_bibliography import doi_issues, duplicate_issues, style_issues
from legalresearch.citation.checks_legal import case_name_issues, statutory_issues
from legalresearch.citation.textparse import Block, Marker, blocks, extract_markers, normalize_claim_code
from legalresearch.db import models
from legalresearch.domain.enums import LegalStatus, SourceKind, VerificationStatus
from legalresearch.domain.normalise import clean_ws
from legalresearch.evidence.ledger import support_summary

ISSUE_CODES = (
    "MISSING_REFERENCE", "UNREFERENCED_BIBLIOGRAPHY", "DUPLICATE_BIBLIOGRAPHY", "BAD_DOI",
    "UNSUPPORTED_CLAIM", "MISSING_PINPOINT", "INCONSISTENT_CASE_NAME",
    "INCORRECT_STATUTORY_CITATION", "UNVERIFIED_AUTHORITY", "STYLE_INCONSISTENCY",
)
SEVERITIES = ("critical", "high", "medium", "low")


@dataclass
class IntegrityReport:
    """Findings for one manuscript (or bibliography preflight)."""

    project_id: int
    style: str = "OSCOLA"
    manuscript_id: int | None = None
    issues: list[dict] = field(default_factory=list)
    checked: dict = field(default_factory=dict)
    external_lookups: int = 0

    def add(self, code: str, severity: str, message: str, location: str = "",
            fix_hint: str = "") -> None:
        if code not in ISSUE_CODES:  # never let a typo invent a code
            raise ValueError(f"unknown issue code: {code}")
        self.issues.append({
            "code": code,
            "severity": severity if severity in SEVERITIES else "medium",
            "message": clean_ws(message),
            "location": clean_ws(location),
            "fix_hint": clean_ws(fix_hint),
        })

    def extend(self, other: "IntegrityReport") -> None:
        self.issues.extend(other.issues)
        self.checked.update(other.checked)

    def for_code(self, code: str) -> list[dict]:
        return [i for i in self.issues if i["code"] == code]

    @property
    def codes(self) -> list[str]:
        return sorted({i["code"] for i in self.issues})

    def summary(self) -> dict:
        counts = {sev: sum(1 for i in self.issues if i["severity"] == sev) for sev in SEVERITIES}
        counts["total"] = len(self.issues)
        counts["blocking"] = counts["critical"] + counts["high"]
        counts["codes"] = self.codes
        return counts

    def as_dict(self) -> dict:
        return {
            "project_id": self.project_id,
            "style": self.style,
            "manuscript_id": self.manuscript_id,
            "summary": self.summary(),
            "counts": self.summary(),
            "issues": [dict(i) for i in self.issues],
            "checked": dict(self.checked),
            "honesty": (
                "Automated structural checks only. No network lookup was performed and no "
                "citation was verified, added or rewritten by this report."
                if not self.external_lookups else
                "Automated structural checks plus machine identifier lookups (Crossref/OpenAlex) "
                f"for {self.external_lookups} citation(s). A machine MATCH is not human "
                "verification and no citation was added or rewritten."
            ),
        }


@dataclass
class _Context:
    """Everything the rules need, loaded once through the caller's session."""

    session: Session
    project_id: int
    style: str
    text: str
    blocks: list[Block]
    markers: list[Marker]
    claims: dict[str, models.ExtractedClaim]
    sources: dict[str, models.ResearchSource]
    sources_by_id: dict[int, models.ResearchSource]
    authorities: dict[int, models.LegalAuthority]
    authorities_by_source: dict[int, models.LegalAuthority]
    cases: list[models.Case]
    provision_labels: dict[int, list[str]]
    bibliography: list[dict]
    all_entries: list[dict]
    cited_source_codes: set[str]
    report: IntegrityReport
    today: str = date.today().isoformat()

    def add(self, code: str, severity: str, message: str, location: str = "", fix_hint: str = "") -> None:
        self.report.add(code, severity, message, location, fix_hint)

    def cited_marker_groups(self) -> list[tuple[object | None, list[Marker]]]:
        """Every distinct claim code cited in the text, with its markers.

        The claim is ``None`` when the text cites a code this project does not have.
        """
        out: list[tuple[object | None, list[Marker]]] = []
        seen: set[str] = set()
        for marker in self.markers:
            if marker.kind != "claim" or not marker.target or marker.target in seen:
                continue
            seen.add(marker.target)
            out.append((self.claims.get(marker.target),
                        [m for m in self.markers if m.target == marker.target]))
        return out

    def cited_claims(self) -> list[tuple[models.ExtractedClaim, list[Marker]]]:
        return [(claim, markers) for claim, markers in self.cited_marker_groups() if claim is not None]


# ------------------------------------------------------------------- entry points


def check_manuscript(
    session: Session,
    project_id: int,
    markdown_text: str | None = None,
    manuscript_id: int | None = None,
    style: str | None = None,
    *,
    external_verification: bool = False,
) -> IntegrityReport:
    """Full integrity pass over a manuscript draft and its bibliography."""
    manuscript = _resolve_manuscript(session, project_id, manuscript_id)
    text = clean_ws(markdown_text) if markdown_text else (manuscript.body_markdown if manuscript else "")
    text = text or ""
    style_key = clean_ws(style or (manuscript.citation_style if manuscript else "OSCOLA")) or "OSCOLA"
    ctx = _build_context(session, project_id, style_key, text, manuscript)

    missing_reference_issues(ctx)
    unsupported_claim_issues(ctx)
    missing_pinpoint_issues(ctx)
    unverified_authority_issues(ctx)
    unreferenced_bibliography_issues(ctx)
    duplicate_issues(ctx)
    doi_issues(ctx)
    style_issues(ctx, stored=list(manuscript.bibliography or []) if manuscript else None)
    case_name_issues(ctx)
    statutory_issues(ctx)

    if external_verification:
        external_citation_lookups(ctx)

    ctx.report.checked.update({
        "manuscript_id": manuscript.id if manuscript else None,
        "manuscript_version": manuscript.version if manuscript else None,
        "word_count": len(text.split()),
        "citation_markers": len([m for m in ctx.markers if m.target]),
        "cited_claim_codes": sorted({m.target for m in ctx.markers if m.kind == "claim" and m.target}),
        "cited_source_codes": sorted(ctx.cited_source_codes),
        "bibliography_entries": len(ctx.bibliography),
        "library_sources": len(ctx.sources),
        "legal_authorities": len(ctx.authorities),
        "today": ctx.today,
        "body_supplied": bool(markdown_text),
    })
    return ctx.report


def check_bibliography_only(session: Session, project_id: int, style: str = "OSCOLA") -> IntegrityReport:
    """Preflight with no manuscript text: duplicates, DOIs, style, unverified authorities."""
    style_key = clean_ws(style) or "OSCOLA"
    ctx = _build_context(session, project_id, style_key, "", None, cited_codes=None,
                         restrict_cited=False)
    duplicate_issues(ctx)
    doi_issues(ctx)
    style_issues(ctx)
    for code in sorted(ctx.cited_source_codes):
        authority = ctx.authorities_by_source.get(ctx.sources[code].id)
        if authority is not None and str(authority.verification_status) != str(VerificationStatus.VERIFIED):
            ctx.add("UNVERIFIED_AUTHORITY", "medium",
                    f"{code} ({authority.code}) is in the bibliography but its verification_status is "
                    f"{authority.verification_status}",
                    location=f"bibliography: {code}",
                    fix_hint="Verify the instrument against its official text before the manuscript relies on it.")
    ctx.report.checked.update({
        "mode": "bibliography_only", "bibliography_entries": len(ctx.bibliography),
        "library_sources": len(ctx.sources), "style": style_key,
    })
    return ctx.report


# ------------------------------------------------------------------------ loading


def _resolve_manuscript(session: Session, project_id: int, manuscript_id: int | None):
    if manuscript_id:
        found = session.get(models.ManuscriptVersion, manuscript_id)
        if found is not None:
            return found
    return session.scalar(
        select(models.ManuscriptVersion)
        .where(models.ManuscriptVersion.project_id == project_id)
        .order_by(models.ManuscriptVersion.version.desc(), models.ManuscriptVersion.id.desc())
    )


def _section_claim_codes(session: Session, manuscript) -> list[str]:
    if manuscript is None:
        return []
    out: list[str] = []
    for section in session.scalars(
        select(models.ManuscriptSection).where(models.ManuscriptSection.manuscript_id == manuscript.id)
        .order_by(models.ManuscriptSection.ordinal)
    ):
        for raw in section.claim_codes or []:
            code = normalize_claim_code(str(raw))
            if code and code not in out:
                out.append(code)
    return out


def _build_context(session: Session, project_id: int, style_key: str, text: str, manuscript,
                   *, cited_codes: list[str] | None = None, restrict_cited: bool = True):
    sources = session.scalars(
        select(models.ResearchSource).where(models.ResearchSource.project_id == project_id)
    ).all()
    claims = session.scalars(
        select(models.ExtractedClaim).where(models.ExtractedClaim.project_id == project_id)
    ).all()
    authorities = session.scalars(
        select(models.LegalAuthority).where(models.LegalAuthority.project_id == project_id)
    ).all()
    cases = session.scalars(select(models.Case).where(models.Case.project_id == project_id)).all()

    markers = extract_markers(text) if text else []
    claim_codes = {m.target for m in markers if m.kind == "claim" and m.target}
    if manuscript is not None and not text:
        claim_codes |= set(cited_codes or [])
    if manuscript is not None:
        claim_codes |= set(_section_claim_codes(session, manuscript))
    claim_codes |= set(cited_codes or [])
    used_codes = sorted(claim_codes) if restrict_cited or text else None

    bibliography = dedupe_bibliography(
        build_bibliography(session, project_id, style_key, only_cited=True, cited_codes=used_codes)
    )
    all_entries = build_bibliography(session, project_id, style_key, only_cited=False)
    cited_source_codes = {e["code"] for e in bibliography}
    for marker in markers:
        if marker.kind == "source" and marker.target:
            cited_source_codes.add(marker.target)

    provision_labels = {
        a.id: [clean_ws(p.provision_ref) for p in (a.provisions or [])] for a in authorities
    }
    report = IntegrityReport(project_id=project_id, style=style_key,
                             manuscript_id=manuscript.id if manuscript else None)
    return _Context(
        session=session, project_id=project_id, style=style_key, text=text,
        blocks=blocks(text) if text else [], markers=markers,
        claims={c.code: c for c in claims},
        sources={s.code: s for s in sources},
        sources_by_id={s.id: s for s in sources},
        authorities={a.id: a for a in authorities},
        authorities_by_source={a.source_id: a for a in authorities},
        cases=list(cases), provision_labels=provision_labels,
        bibliography=bibliography, all_entries=all_entries,
        cited_source_codes=cited_source_codes, report=report,
    )


# ------------------------------------------------------------------------- external lookups


def external_citation_lookups(ctx: _Context) -> None:
    """Run one identifier lookup per stored citation and keep each verdict as its own row."""
    from legalresearch.citation.verify import verify_citation

    citations = ctx.session.scalars(
        select(models.Citation)
        .where(models.Citation.project_id == ctx.project_id)
        .order_by(models.Citation.id)
    ).all()
    verdicts: dict[str, int] = {}
    for citation in citations:
        row = verify_citation(ctx.session, citation, project_id=ctx.project_id)
        verdicts[row.result] = verdicts.get(row.result, 0) + 1
    ctx.report.external_lookups = len(citations)
    ctx.report.checked["citation_lookups"] = len(citations)
    ctx.report.checked["citation_lookup_verdicts"] = verdicts


# ------------------------------------------------------------------------- rules


def missing_reference_issues(ctx: _Context) -> None:
    """A citation in the text that no record can back."""
    for marker in ctx.markers:
        if marker.kind == "footnote" and not marker.target:
            ctx.add("MISSING_REFERENCE", "high",
                    f"footnote [^{marker.footnote_label}] has no definition or names no claim/source",
                    location=marker.location,
                    fix_hint="Add the footnote text with its CLM-/SRC- code, or delete the marker.")
    for claim, markers in ctx.cited_marker_groups():
        if claim is None:
            code = markers[0].target
            ctx.add("MISSING_REFERENCE", "high",
                    f"the manuscript cites {code}, which is not a claim in this project",
                    location=markers[0].location,
                    fix_hint=f"Create the claim {code} with its evidence, or remove the citation marker.")
            continue
        unresolved = [ev for ev in claim.evidences if ev.source is None]
        for ev in unresolved:
            ctx.add("MISSING_REFERENCE", "high",
                    f"{claim.code} links to source id {ev.source_id}, which no longer exists in the library",
                    location=f"claim {claim.code}",
                    fix_hint="Re-attach the evidence to a live source record or delete the dangling link.")
        supporting = [ev for ev in claim.evidences if ev.relation == "SUPPORTS" and ev.source is not None]
        if claim.evidences and not supporting and not unresolved:
            ctx.add("MISSING_REFERENCE", "medium",
                    f"{claim.code} is cited in the text but only has non-supporting evidence "
                    f"({', '.join(sorted({ev.relation for ev in claim.evidences}))})",
                    location=f"claim {claim.code}",
                    fix_hint="Either add a supporting source or rewrite the sentence to reflect the counter-authority.")


def unsupported_claim_issues(ctx: _Context) -> None:
    for claim, markers in ctx.cited_claims():
        summary = support_summary(ctx.session, claim.id)
        if summary.supporting:
            continue
        core = clean_ws(str(claim.importance)).upper() == "CORE"
        ctx.add("UNSUPPORTED_CLAIM", "high" if core else "medium",
                f"{claim.code} is cited in the manuscript but has no SUPPORTS evidence "
                f"(contradicting: {summary.contradicting}, contextual: {summary.contextual})",
                location=f"{markers[0].location} (claim {claim.code})",
                fix_hint="Attach a supporting source with a pinpoint, or cut the sentence: "
                         "an unsupported proposition cannot go to a reviewer as a finding.")


def missing_pinpoint_issues(ctx: _Context) -> None:
    for claim, markers in ctx.cited_claims():
        needs = bool(claim.needs_pinpoint) or claim.expected_source_kind == SourceKind.PRIMARY_LEGAL_AUTHORITY
        if not needs or not (claim.statute_ref or claim.case_ref):
            continue
        located = [
            ev for ev in claim.evidences
            if ev.relation == "SUPPORTS" and (clean_ws(ev.pinpoint) or clean_ws(ev.locator) or ev.page)
        ]
        if located:
            continue
        ctx.add("MISSING_PINPOINT", "medium",
                f"{claim.code} cites {claim.statute_ref or claim.case_ref} without a pinpoint on any "
                "supporting evidence",
                location=f"{markers[0].location} (claim {claim.code})",
                fix_hint="Record the section/paragraph/page actually relied on; a citation without a "
                         "pinpoint cannot be checked against the official text.")


def unverified_authority_issues(ctx: _Context) -> None:
    seen: set[tuple[str, str]] = set()
    for claim, markers in ctx.cited_claims():
        core = clean_ws(str(claim.importance)).upper() == "CORE"
        for ev in claim.evidences:
            if ev.relation != "SUPPORTS" or ev.source is None:
                continue
            authority = ctx.authorities_by_source.get(ev.source_id)
            if authority is None:
                continue
            status = str(authority.verification_status)
            if status == str(VerificationStatus.VERIFIED):
                continue
            key = (authority.code, status)
            if key in seen:
                continue
            seen.add(key)
            ctx.add("UNVERIFIED_AUTHORITY", "high" if core else "medium",
                    f"{claim.code} relies on {authority.code} ({clean_ws(str(authority.full_citation))[:60]}) "
                    f"whose verification_status is {status}",
                    location=f"claim {claim.code} / authority {authority.code}",
                    fix_hint="Open the official text, record the version and commencement, then have a "
                             "named reviewer mark it VERIFIED." if core else
                             "Check the official text before this authority carries any weight.")
    for authority in ctx.authorities.values():
        if str(authority.verification_status) == str(VerificationStatus.VERIFIED):
            continue
        status_note = clean_ws(str(getattr(authority, "legal_status", "") or "")).upper()
        if status_note == LegalStatus.UNKNOWN.value:
            ctx.add("UNVERIFIED_AUTHORITY", "low",
                    f"{authority.code} has legal_status UNKNOWN and is not verified",
                    location=f"authority {authority.code}",
                    fix_hint="Record the instrument's current status from an official source.")


def unreferenced_bibliography_issues(ctx: _Context) -> None:
    """In the bibliography but never cited by the manuscript."""
    rendered = {e["code"]: e for e in ctx.all_entries}
    for code in sorted(set(rendered) - ctx.cited_source_codes):
        entry = rendered[code]
        ctx.add("UNREFERENCED_BIBLIOGRAPHY", "low",
                f"{code} appears in the bibliography but no cited claim leads to it "
                f"({entry['category']})",
                location=f"bibliography: {code}",
                fix_hint="Cite it where it is used, or remove it: an unreferenced entry implies a "
                         "source the manuscript never actually relied on.")
