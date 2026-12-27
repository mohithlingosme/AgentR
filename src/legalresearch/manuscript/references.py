"""Turning `[[CLM-0007]]` markers into numbered notes for the exporters.

The manuscript body cites claims, not sources: a claim is the thing the evidence ledger
supports. An export therefore resolves each marker into the citation of the sources that
actually support it, with the pinpoint the researcher recorded. When a marker resolves
to nothing, the note says so in words — an export must never quietly drop a citation or
dress an unsupported sentence up as though it were referenced.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.citation.bibliography import build_bibliography, dedupe_bibliography
from legalresearch.citation.styles import format_source
from legalresearch.citation.textparse import (
    FOOTNOTE_DEF_RE, FOOTNOTE_REF_RE, INLINE_MARKER_RE, normalize_claim_code,
    normalize_source_code,
)
from legalresearch.db import models
from legalresearch.domain.enums import HUMAN_ONLY_STATUSES, VerificationStatus
from legalresearch.domain.normalise import clean_ws
from legalresearch.evidence.ledger import support_summary

PLACEHOLDER_RE = re.compile(r"\[[a-z/ ]+ missing\]")
_CODE_RE = re.compile(r"\b(?:CLM-\d{2,6}|SRC-[0-9A-Za-z]{2,8})\b")
NOTE_TOKEN = "[[NOTE:{}]]"

#: What a note says when the claim it cites has not been settled by a person.
#:
#: The ledger only lets a named ``USER`` raise a claim into ``HUMAN_ONLY_STATUSES``
#: (`evidence/ledger.py`), so membership in that set is the one thing that distinguishes a
#: verified proposition from machine output that has been *linked* to a source. Linking is not
#: verifying, and an exported footnote that reads ``See X, s 4`` next to a `NOT_VERIFIED` claim
#: tells a reader the opposite of what the ledger knows. The wording is deliberately flat: it
#: states the recorded state and what may not be concluded from it, without editorialising about
#: the researcher's draft.
NOT_SETTLED_NOTE = {
    VerificationStatus.NOT_VERIFIED.value: (
        "claim not yet verified by a named human — the source supports the wording, "
        "the ledger does not treat the proposition as settled"),
    VerificationStatus.INACCESSIBLE.value: (
        "source recorded as inaccessible — the passage behind this claim was never read, "
        "so nothing here confirms it"),
    VerificationStatus.CONTRADICTED.value: (
        "evidence on record contradicts this claim — citing it records the dispute, "
        "not a resolution of it"),
}


def claim_qualification(claim) -> str:
    """The sentence an exported note must carry when ``claim`` is not human-settled, else ``""``.

    Empty for ``VERIFIED`` and ``PARTIALLY_VERIFIED``: those two states can only have been recorded
    by a person, and a footnote that repeated "verified" would add nothing a reader can act on.
    """
    if claim is None:
        return ""
    status = str(getattr(claim, "verification_status", "") or "")
    if status in {str(member.value) for member in HUMAN_ONLY_STATUSES}:
        return ""
    stated = NOT_SETTLED_NOTE.get(status) or (
        f"claim carries the verification state {status or 'unknown'} — not a human sign-off")
    if bool(getattr(claim, "disputed", False)):
        stated += "; the researcher has marked this claim disputed"
    return stated


@dataclass
class NotePlan:
    """Body with `[[NOTE:n]]` tokens, the notes in order, and per-cited-claim status."""

    body: str = ""
    notes: list[dict] = field(default_factory=list)
    claims: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def note_count(self) -> int:
        return len(self.notes)


def project_sources(session: Session, project_id: int) -> dict[str, models.ResearchSource]:
    rows = session.scalars(
        select(models.ResearchSource).where(models.ResearchSource.project_id == project_id)
    ).all()
    return {s.code: s for s in rows}


def project_claims(session: Session, project_id: int) -> dict[str, models.ExtractedClaim]:
    rows = session.scalars(
        select(models.ExtractedClaim).where(models.ExtractedClaim.project_id == project_id)
    ).all()
    return {c.code: c for c in rows}


def bibliography_entries(session: Session, project_id: int, style: str) -> dict[str, dict]:
    entries = dedupe_bibliography(
        build_bibliography(session, project_id, style, only_cited=False)
    )
    return {e["code"]: e for e in entries}


def build_note_plan(
    session: Session,
    project_id: int,
    body_markdown: str,
    style: str = "OSCOLA",
    *,
    sources: dict[str, models.ResearchSource] | None = None,
    claims: dict[str, models.ExtractedClaim] | None = None,
    entries: dict[str, dict] | None = None,
) -> NotePlan:
    """Replace every citation marker with a sequential note token and collect the text."""
    plan = NotePlan()
    sources = project_sources(session, project_id) if sources is None else sources
    claims = project_claims(session, project_id) if claims is None else claims
    entries = bibliography_entries(session, project_id, style) if entries is None else entries
    order: list[dict] = []
    seen: dict[tuple, int] = {}
    claim_text, source_text = _resolvers(sources, entries, claims, style, plan)

    def note_for(key: tuple, text: str, codes: list[str], claim_code: str = "") -> int:
        if key in seen:
            return seen[key]
        order.append({"n": len(order) + 1, "text": clean_ws(text), "codes": codes, "claim": claim_code})
        seen[key] = len(order)
        return len(order)

    def inline(match: re.Match) -> str:
        target, pinpoint = match.group(1), clean_ws(match.group(2) or "")
        claim_code = normalize_claim_code(target)
        if claim_code:
            text, codes = claim_text(claim_code, pinpoint)
            return NOTE_TOKEN.format(note_for(("claim", claim_code, pinpoint), text, codes, claim_code))
        source_code = normalize_source_code(target)
        text, codes = source_text(source_code, pinpoint)
        return NOTE_TOKEN.format(note_for(("source", source_code, pinpoint), text, codes, ""))

    body = INLINE_MARKER_RE.sub(inline, body_markdown or "")
    body = _renumber_footnotes(body, claims, sources, entries, style, plan, note_for)
    plan.body = body
    plan.notes = order
    plan.claims = claim_sidebar(session, claims, order)
    return plan


# The two resolvers need the shared caches, so they are built inside build_note_plan.
def _resolvers(sources, entries, claims, style, plan: NotePlan):
    def claim_text(code: str, pinpoint: str) -> tuple[str, list[str]]:
        claim = claims.get(code)
        if claim is None:
            plan.warnings.append(f"{code} is cited in the manuscript but is not a claim in this project")
            return f"[citation unresolved: {code}]", []
        return supporting_text(claim, sources, entries, style, pinpoint, plan), [
            clean_ws(getattr(ev.source, "code", "") or "")
            for ev in claim.evidences if ev.relation == "SUPPORTS" and ev.source is not None
        ]

    def source_text(code: str, pinpoint: str) -> tuple[str, list[str]]:
        entry = entries.get(code)
        source = sources.get(code)
        if entry is None or source is None:
            plan.warnings.append(f"{code} is cited directly but is not in this project's library")
            return f"[citation unresolved: {code}]", []
        text = format_source(source, style, pinpoint=pinpoint).text if pinpoint else entry["text"]
        record_gaps(text, code, plan)
        return text, [code]

    return claim_text, source_text


def supporting_text(claim, sources, entries, style, pinpoint, plan: NotePlan) -> str:
    """Citation text for everything the ledger says supports this claim.

    A claim that no person has verified is exported *with that fact in the note*. The alternative is
    a footnote that looks exactly like the footnote of a checked proposition, which is how an
    unverified sentence survives a review and reaches an editor.
    """
    qualification = claim_qualification(claim)
    parts: list[str] = []
    for ev in claim.evidences:
        if ev.relation != "SUPPORTS" or ev.source is None:
            continue
        code = clean_ws(getattr(ev.source, "code", "") or "")
        located = clean_ws(pinpoint) or clean_ws(ev.pinpoint) or clean_ws(ev.locator)
        source = sources.get(code)
        if source is not None and located:
            text = format_source(source, style, pinpoint=located).text
        else:
            entry = entries.get(code)
            text = entry["text"] if entry else ""
        if text and text not in parts:
            parts.append(text)
            record_gaps(text, code, plan)
    if parts:
        if qualification:
            plan.warnings.append(f"{claim.code} is cited as settled but {qualification}")
            return f"{'; '.join(parts)} — {qualification}"
        return "; ".join(parts)
    relations = sorted({ev.relation for ev in claim.evidences}) or ["none"]
    plan.warnings.append(
        f"{claim.code} has no supporting evidence (relations recorded: {', '.join(relations)})"
    )
    if qualification:
        plan.warnings.append(f"{claim.code} is cited as settled but {qualification}")
        return f"[{claim.code}: no supporting source on record; {qualification}]"
    return f"[{claim.code}: no supporting source on record]"


def record_gaps(text: str, code: str, plan: NotePlan) -> None:
    for match in PLACEHOLDER_RE.finditer(text or ""):
        warning = f"{code or 'citation'}: {match.group(0)} — the record does not carry that metadata"
        if warning not in plan.warnings:
            plan.warnings.append(warning)


def _renumber_footnotes(body, claims, sources, entries, style, plan, note_for) -> str:
    """Existing `[^label]` footnotes join the same note sequence, in order of appearance.

    A footnote definition that names a CLM/SRC code gets that citation appended, so the
    exported note carries the reference itself rather than a private reminder.
    """
    definitions: dict[str, str] = {}
    kept: list[str] = []
    for line in (body or "").split("\n"):
        match = FOOTNOTE_DEF_RE.match(line)
        if match:
            definitions[match.group(1).strip()] = clean_ws(match.group(2))
            continue
        kept.append(line)
    text = "\n".join(kept)
    claim_text, source_text = _resolvers(sources, entries, claims, style, plan)

    mapping: dict[str, int] = {}
    for match in FOOTNOTE_REF_RE.finditer(text):
        label = match.group(1).strip()
        if label in mapping:
            continue
        raw = definitions.get(label, "")
        codes = [c for c in (_normalise_code(t) for t in _codes_in(raw)) if c]
        claim_code = next((c for c in codes if c.startswith("CLM")), "")
        note_text = raw or f"[footnote {label!r} has no text]"
        for code in codes:
            extra, _ = claim_text(code, "") if code.startswith("CLM") else source_text(code, "")
            if extra and extra not in note_text:
                note_text = f"{note_text} — {extra}"
        mapping[label] = note_for(("footnote", label), note_text, codes, claim_code)

    return FOOTNOTE_REF_RE.sub(lambda m: NOTE_TOKEN.format(mapping[m.group(1).strip()]), text)


def _normalise_code(token: str) -> str:
    return normalize_claim_code(token) or normalize_source_code(token)


def _codes_in(text: str) -> list[str]:
    return [clean_ws(m.group(0)) for m in _CODE_RE.finditer(text or "")]


def claim_sidebar(session: Session, claims: dict, notes: list[dict]) -> list[dict]:
    """Per-cited-claim rows: what a reader (and the HTML badge) is entitled to see."""
    out: list[dict] = []
    for code in dict.fromkeys(n.get("claim", "") for n in notes if n.get("claim")):
        note_codes = sorted({c for n in notes if n.get("claim") == code for c in n.get("codes") or []})
        claim = claims.get(code)
        if claim is None:
            out.append({
                "code": code, "text": "", "importance": "", "verification_status": "MISSING",
                "supporting": 0, "contradicting": 0, "pinpoint": False, "sources": note_codes,
                "note": "cited in the manuscript but not a claim in this project",
            })
            continue
        summary = support_summary(session, claim.id)
        out.append({
            "code": claim.code,
            "text": clean_ws(claim.claim_text)[:220],
            "importance": clean_ws(str(claim.importance or "")),
            "verification_status": str(claim.verification_status),
            "supporting": summary.supporting,
            "contradicting": summary.contradicting,
            "pinpoint": summary.has_pinpoint_support,
            "sources": note_codes,
        })
    return out


def notes_markdown(notes: list[dict]) -> str:
    """Markdown footnote definitions for the numbered notes."""
    return "\n\n".join(f"[^{n['n']}]: {n['text']}" for n in notes)


def notes_plain(notes: list[dict]) -> list[str]:
    return [f"{n['n']}. {n['text']}" for n in notes]
