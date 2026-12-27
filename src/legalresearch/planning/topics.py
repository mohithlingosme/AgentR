"""Topic discovery, as a deterministic service the agents and the API both call.

Keeping this out of the agent class is deliberate (§4 of the brief: *use deterministic Python
processing wherever possible*). Every candidate below is assembled from rows the project already
has — recorded gaps, theme clusters, authorities whose in-force status is unconfirmed, comparator
jurisdictions, captured documents — and every score states the counts it came from. Nothing here
claims a topic is novel; that is what the originality engine is for, and it says so on its own
output. A framing built from a template is labelled ``signal_derived_framing`` so a reader can see
it was generated as a *question to investigate* rather than found in the literature.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.enums import ApprovalState, LegalStatus, TopicStatus
from legalresearch.domain.timeutils import utc_now
from legalresearch.evidence.ledger import VerificationDenied
from legalresearch.services import profile as profile_service
from legalresearch.services import projects as project_service

#: The brief asks for at least ten candidates. Reaching the floor is only honest if the extra
#: candidates say where they came from, which is why ``origin`` and ``basis`` travel with each one.
MIN_CANDIDATES = 10

TOPIC_RUBRIC = {
    "significance": 0.25,
    "feasibility": 0.20,
    "originality_room": 0.20,
    "data_access": 0.15,
    "profile_fit": 0.20,
}

RUBRIC_NOTE = (
    "weights: significance 0.25, feasibility 0.20, originality room 0.20, data access 0.15, "
    "profile fit 0.20; every subscore lists the record counts and profile inputs behind it"
)

#: Framings applied when the recorded signals alone do not fill the candidate list. ``{subject}``
#: is always a string taken from a stored row, never invented text.
FRAMINGS: tuple[tuple[str, str, str], ...] = (
    ("legislative", "Whether {subject} reaches conduct by a system that acts without a human in the loop",
     "Statutory language is drafted for human actors; an agent that executes a chain of steps may "
     "sit outside the definition while producing the same effect."),
    ("regulatory", "Regulatory perimeter of {subject} when the operator and the model provider differ",
     "Guidance addressed to a regulated entity does not automatically bind the vendor that supplies "
     "its automated component."),
    ("institutional", "Evidentiary weight of records produced under {subject}",
     "Attribution and integrity of machine-generated records decide what a regulator or court can "
     "build on them."),
    ("judicial", "How judicial treatment of {subject} has shifted as the conduct changed",
     "A line of authority can stay reported as good law while the facts it was applied to move away "
     "from it."),
    ("comparative", "Where {subject} diverges between the jurisdictions this project compares",
     "Divergence is the interesting part of a comparison; convergence says the literature already "
     "has an answer."),
    ("gap", "What the collected literature leaves unanswered about {subject}",
     "A recorded gap or thin theme cluster is the cheapest place to look for a contribution, and the "
     "easiest place to be wrong about."),
    ("remedial", "What remedy {subject} gives a person harmed by the conduct it regulates",
     "A duty without a remedy leaves the accountability question open even where liability is clear."),
    ("temporal", "How {subject} applies to conduct that began before it commenced",
     "Commencement and transitional provisions decide which version of the rule governs the facts."),
    ("enforcement", "Which body enforces {subject}, and with what powers",
     "The allocation of enforcement authority decides whether the rule has a practical route."),
    ("procedural", "What a claimant must prove to rely on {subject}",
     "The elements and standard of proof decide who can actually invoke the rule, as against who "
     "merely benefits from it."),
)

#: A named pair reads as a comparison; the generic framing's "jurisdictions this project compares"
#: would leave the reader to look that pair up somewhere else.
_COMPARATOR_FRAMING: tuple[str, str, str] = (
    "comparative", "How {subject} diverges, and what the difference explains",
    "Divergence is the part of a comparison that produces something; convergence usually means the "
    "answer already exists.")


# --------------------------------------------------------------------- signal collection


def collect_signals(session: Session, project_id: int) -> dict:
    """Everything topic scoring reads, as plain counts plus the record codes behind them."""
    sources = list(session.scalars(
        select(models.ResearchSource)
        .where(models.ResearchSource.project_id == project_id)
        .order_by(models.ResearchSource.id).limit(400)).all())
    captured = {"EXTRACTED", "FULL_TEXT_AVAILABLE", "DOWNLOADED", "LINK_FOUND"}
    fulltext = sum(1 for x in sources if (x.full_text_status or "").upper() in captured)
    authorities = list(session.scalars(
        select(models.LegalAuthority).where(models.LegalAuthority.project_id == project_id)
        .order_by(models.LegalAuthority.id).limit(400)).all())
    cases = list(session.scalars(
        select(models.Case).where(models.Case.project_id == project_id)
        .order_by(models.Case.id).limit(200)).all())
    gaps = list(session.scalars(
        select(models.ResearchGap).where(models.ResearchGap.project_id == project_id)
        .order_by(models.ResearchGap.confidence.desc()).limit(60)).all())
    themes = list(session.scalars(
        select(models.LiteratureTheme).where(models.LiteratureTheme.project_id == project_id)
        .order_by(models.LiteratureTheme.name)).all())
    questions = list(session.scalars(
        select(models.ResearchQuestion)
        .where(models.ResearchQuestion.project_id == project_id)
        .order_by(models.ResearchQuestion.code)).all())
    documents = session.scalar(
        select(func.count(models.Document.id)).where(models.Document.project_id == project_id)) or 0
    failures = session.execute(
        select(models.ApiUsage.provider, func.count(models.ApiUsage.id))
        .where(models.ApiUsage.project_id == project_id,
               models.ApiUsage.status.in_(["ERROR", "BLOCKED", "RATE_LIMITED"]))
        .group_by(models.ApiUsage.provider)).all()
    project = session.scalar(select(models.ResearchProject)
                             .where(models.ResearchProject.id == project_id))
    profile = profile_service.stored_profile(session)
    kind_tally: Counter = Counter((s.kind or "") for s in sources)
    return {
        "project_id": project_id,
        "code": getattr(project, "code", ""),
        "title": getattr(project, "title", ""),
        "research_problem": getattr(project, "research_problem", ""),
        "short_title": getattr(project, "short_title", ""),
        "jurisdiction": getattr(project, "jurisdiction", "India"),
        "comparators": list(getattr(project, "comparator_jurisdictions", []) or []),
        "keywords": list(getattr(project, "keywords", []) or []),
        "source_count": len(sources),
        "sources": sources,
        "full_text_count": fulltext,
        "by_kind": dict(kind_tally),
        "authorities": authorities,
        "authority_count": len(authorities),
        "primary_authority_count": sum(1 for a in authorities if a.is_primary),
        "voluntary_guidance_count": sum(1 for a in authorities if a.is_voluntary_guidance),
        "unconfirmed_authority_count": sum(
            1 for a in authorities
            if str(a.legal_status or "").upper() in
            ("", LegalStatus.UNKNOWN.value, LegalStatus.UNDER_CHALLENGE.value,
             LegalStatus.PARTIALLY_NOTIFIED.value, LegalStatus.NOT_YET_IN_FORCE.value)),
        "disputed_authority_count": sum(1 for a in authorities if a.disputed_interpretation),
        "cases": [{"id": c.id,
                   "code": getattr(c.authority, "code", "") or f"CASE-{c.id}",
                   "case_name": c.case_name, "court": c.court,
                   "ratio": c.ratio_decidendi} for c in cases],
        "case_count": len(cases),
        "analysed_case_count": sum(1 for c in cases if (c.ratio_decidendi or "") not in ("", "NOT_ANALYSED")),
        "document_count": int(documents),
        "themes": [t.name for t in themes],
        "theme_record_counts": {t.name: _theme_size(session, project_id, t) for t in themes},
        "recorded_gaps": [{"id": g.id, "code": g.code, "title": g.title, "gap_type": g.gap_type,
                           "confidence": float(g.confidence or 0.0)} for g in gaps],
        "questions": [{"code": q.code, "question": q.question} for q in questions],
        # A list, not a set. This dict travels inside an agent's output payload, which is written to
        # a JSON column — and `json.dumps` refuses a set, so the topic step would fail at commit time
        # with everything else about the run looking healthy. The only reader below asks `in`.
        "existing_question_texts": sorted({q.question.strip().lower() for q in questions}),
        "unreliable_providers": [{"provider": p, "count": int(n)} for p, n in failures],
        # The researcher's own statement of interests, kept separate from project rows so a
        # candidate built from it can say so. Empty until a profile is saved; research areas
        # ship with defaults and are weighted starting priorities, not restrictions.
        "profile_interests": list(profile.get("interests") or [])[:12],
        "profile_subjects": list(profile.get("legal_subjects") or [])[:12],
        "profile_disciplines": list(profile.get("disciplines") or [])[:8],
        "profile_jurisdictions": list(profile.get("jurisdictions") or [])[:8],
        "profile_methodologies": list(profile.get("methodologies") or [])[:8],
        "profile_areas": list(profile.get("research_areas") or [])[:12],
        "profile_avoid_areas": list(profile.get("avoid_areas") or [])[:20],
        "profile_weekly_hours": float(profile.get("weekly_hours") or 0.0),
        "profile_budget_inr": float(profile.get("budget_inr") or 0.0),
        "profile_technology_interests": list(profile.get("technology_interests") or [])[:12],
        "profile_financial_interests": list(profile.get("financial_interests") or [])[:12],
        # The §5.1 split, carried as stated. A primary jurisdiction and a comparator jurisdiction
        # are different claims about a project, and the language, skill and constraint lists bound
        # what a plan may propose; none of them score a candidate.
        "profile_primary_jurisdictions": list(profile.get("primary_jurisdictions") or [])[:8],
        "profile_comparator_jurisdictions": list(profile.get("comparator_jurisdictions") or [])[:8],
        "profile_languages": list(profile.get("languages") or [])[:8],
        "profile_skills": list(profile.get("skills") or [])[:8],
        "profile_hardware_constraints": list(profile.get("hardware_constraints") or [])[:6],
        "profile_database_access": list(profile.get("database_access") or [])[:10],
        "profile_model_constraints": list(profile.get("model_constraints") or [])[:6],
        "profile_objectives": dict(profile.get("objectives") or {}),
    }


def _theme_size(session: Session, project_id: int, theme: models.LiteratureTheme) -> int:
    try:
        return int(session.scalar(
            select(func.count(models.AcademicPaper.id))
            .join(models.AcademicPaper.themes)
            .where(models.LiteratureTheme.id == theme.id)) or 0)
    except Exception:  # the association table shape is not worth failing a listing over
        return 0


# --------------------------------------------------------------------- scoring


def _phrase_in(haystack: str, phrase: str) -> bool:
    needle = _clean(phrase, 120).lower()
    if not needle:
        return False
    return re.search(r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])", haystack) is not None


def _profile_fit(cand: dict, signals: dict) -> dict:
    """How a candidate sits against the saved profile's weighted areas, honestly derived.

    An avoided area scores 0.0 but does not remove the candidate; a configured area's weight
    scales the subscore (weight 10 = 5.0 for a particular-interest match, 4.0 for an area-name
    match); an unmatched candidate keeps a low floor so project-recorded topics remain visible.
    """
    haystack = " ".join([
        str(cand.get("working_title") or ""),
        str(cand.get("problem_statement") or ""),
        " ".join(str(b) for b in (cand.get("basis") or [])),
    ]).lower()
    avoid_hits = [str(t) for t in (signals.get("profile_avoid_areas") or [])
                  if _phrase_in(haystack, t)]
    if avoid_hits:
        return {"value": 0.0, "inputs": (
            f"matches an area the saved profile asks to deprioritise: {avoid_hits[0]!r}; "
            "ranking is lowered, the candidate is not excluded")}
    areas = sorted(
        (a for a in (signals.get("profile_areas") or []) if isinstance(a, dict)),
        key=lambda a: (-float(a.get("weight") or 0.0), str(a.get("name") or "").lower()))
    if areas:
        best: tuple[float, dict, str, bool] | None = None
        for area in areas:
            name = str(area.get("name") or "").strip()
            try:
                weight = max(0.0, min(10.0, float(area.get("weight") or 0.0)))
            except (TypeError, ValueError):
                weight = 0.0
            subs = [str(s) for s in (area.get("sub_interests") or []) if str(s).strip()]
            sub_hits = [s for s in subs if _phrase_in(haystack, s)]
            name_hit = bool(name) and _phrase_in(haystack, name)
            if not sub_hits and not name_hit:
                continue
            factor = 1.0 if sub_hits else 0.8
            value = round(min(5.0, (weight / 10.0) * 5.0 * factor), 2)
            term = sub_hits[0] if sub_hits else name
            if best is None or value > best[0]:
                best = (value, area, term, bool(sub_hits))
        if best is not None:
            value, area, term, specific = best
            name = str(area.get("name") or area.get("key") or "research area")
            weight = float(area.get("weight") or 0.0)
            return {"value": value, "inputs": (
                f"matches saved profile area {name!r} (weight {weight:g}/10) on "
                f"{'particular interest' if specific else 'area name'} {term!r}; "
                f"{len(areas)} configured area(s)")}
        return {"value": 1.0, "inputs": (
            f"no configured research area matched this candidate; {len(areas)} area(s) are "
            "configured in the saved profile, so a matching topic ranks above it")}
    legacy = ([str(s) for s in (signals.get("profile_subjects") or [])]
              + [str(s) for s in (signals.get("profile_interests") or [])])
    hits = [s for s in legacy if _phrase_in(haystack, s)]
    if hits:
        return {"value": 3.0, "inputs": (
            f"matches saved profile subject or interest {hits[0]!r}; no weighted research "
            "areas are configured")}
    return {"value": 2.5, "inputs": (
        "no research areas or profile interests are configured; this subscore is neutral "
        "(2.5/5)")}


def score_candidate(cand: dict, signals: dict) -> dict:
    """Five subscores, each stating the inputs that produced it, so the ranking is arguable."""
    n_sources = signals["source_count"]
    significance = min(3.0, n_sources / 12.0) + min(1.0, signals["authority_count"] / 6.0)
    if signals["case_count"]:
        significance += 1.0
    if cand.get("basis"):
        significance += 0.5
    significance = round(min(5.0, significance), 2)

    access_rate = (signals["full_text_count"] / n_sources) if n_sources else 0.0
    data_access = round(min(5.0, 1.0 + access_rate * 4.0
                            + min(1.0, signals["primary_authority_count"] / 5.0)), 2)

    feasibility = 1.5 + (2.0 if n_sources >= 8 else n_sources / 4.0)
    if signals["authority_count"]:
        feasibility += 1.0
    if signals["unreliable_providers"]:
        feasibility -= 1.0
    feasibility = round(min(5.0, max(0.0, feasibility)), 2)

    gap_conf = max([g["confidence"] for g in signals["recorded_gaps"]] or [0.0])
    overlap_risk = min(1.0, n_sources / 60.0)
    originality_room = round(max(0.0, min(5.0, gap_conf * 5.0 + (1.0 - overlap_risk) * 2.5)), 2)
    profile_fit = _profile_fit(cand, signals)

    return {
        "significance": {"value": significance, "inputs": (
            f"{n_sources} library records, {signals['authority_count']} authorities, "
            f"{signals['case_count']} cases, {len(cand.get('basis') or [])} supporting row(s)")},
        "data_access": {"value": data_access, "inputs": (
            f"{signals['full_text_count']}/{n_sources} records with captured text or a found link, "
            f"{signals['primary_authority_count']} primary authorities")},
        "feasibility": {"value": feasibility, "inputs": (
            f"record and authority coverage; {len(signals['unreliable_providers'])} "
            f"provider(s) that errored or were blocked for this project")},
        "originality_room": {"value": originality_room, "inputs": (
            f"best recorded gap confidence {gap_conf:.2f}, dense-cluster risk {overlap_risk:.2f} "
            f"({n_sources} records in the collected corpus)")},
        "profile_fit": profile_fit,
    }


def composite_of(scores: dict) -> float:
    return round(sum((scores.get(k, {}) or {}).get("value", 0.0) * w
                     for k, w in TOPIC_RUBRIC.items()), 2)


def _key(title: str) -> str:
    return hashlib.sha1((title or "").strip().lower()[:180].encode("utf-8"), usedforsecurity=False).hexdigest()[:12]


def _clean(text: str, limit: int = 220) -> str:
    flat = re.sub(r"\s+", " ", str(text or "")).strip()
    return flat[:limit]


# --------------------------------------------------------------------- candidate seeding


def _candidate(subject: str, framing: tuple[str, str, str], *, origin: str, basis: list[str],
               signals: dict, comparator: str = "",
               limitations: list[str] | None = None) -> dict:
    friction_type, template, why = framing
    # A citation or stored title can contain braces, which str.format would read as a placeholder.
    subject = subject.replace("{", "").replace("}", "")
    title = _clean(template.format(subject=subject), 200)
    comparators = [comparator] if comparator else list(signals["comparators"])[:2]
    return {
        "key": _key(title),
        "working_title": title,
        "problem_statement": _clean(f"{why} Subject taken from: {_clean(subject, 120)}", 1200),
        "friction_type": friction_type,
        "origin": origin,
        "jurisdiction": signals["jurisdiction"],
        "comparator_jurisdictions": comparators,
        "draft_questions": [
            _clean(f"Which recorded instrument or authority speaks to {subject[:80]}?", 300),
            _clean("What does the collected corpus not answer about this framing?", 300),
        ],
        "interdisciplinary_links": _links(signals),
        "basis": [b for b in basis if b][:12],
        "limitations": list(limitations) if limitations else [
            "framing derived from project records; not a finding about the literature",
        ],
    }


def _links(signals: dict) -> list[str]:
    links = []
    if signals["full_text_count"]:
        links.append("evidence handling / document integrity")
    if signals["case_count"]:
        links.append("litigation practice")
    if signals["by_kind"].get("SCHOLARLY_PUBLICATION"):
        links.append("information systems governance")
    return links[:3]


def seed_candidates(signals: dict, extra: list[dict] | None = None) -> list[dict]:
    """Build candidates from recorded rows only, then top up with labelled framings."""
    out: list[dict] = []
    seen: set[str] = set()

    def push(cand: dict) -> None:
        if cand["key"] in seen:
            return
        seen.add(cand["key"])
        out.append(cand)

    for gap in signals["recorded_gaps"][:6]:
        push(_candidate(gap["title"], ("gap", "{subject}",
                                      "Recorded as a gap during this project's own assessment."),
                       origin="recorded_gap", basis=[gap.get("code") or f"GAP-{gap['id']}"],
                       signals=signals))
    for theme in signals["themes"][:5]:
        push(_candidate(f"the '{theme}' literature", ("gap", "{subject}",
                                                      "This theme clustered records in the library."),
                       origin="theme_cluster",
                       basis=[f"theme:{theme}", f"records={signals['theme_record_counts'].get(theme, 0)}"],
                       signals=signals))
    disputed = [a for a in signals["authorities"] if a.disputed_interpretation][:3]
    for auth in disputed:
        push(_candidate(_clean(auth.short_citation or auth.full_citation, 120), FRAMINGS[3], origin="disputed_authority",
                       basis=[auth.code], signals=signals))
    thin = [a for a in signals["authorities"]
            if str(a.legal_status or "").upper() in
            ("", LegalStatus.UNKNOWN.value, LegalStatus.UNDER_CHALLENGE.value)][:4]
    for auth in thin:
        push(_candidate(_clean(auth.short_citation or auth.full_citation, 120), FRAMINGS[0],
                       origin="unconfirmed_status", basis=[auth.code], signals=signals))
    voluntary = [a for a in signals["authorities"] if a.is_voluntary_guidance][:2]
    for auth in voluntary:
        push(_candidate(_clean(auth.short_citation or auth.full_citation, 120), FRAMINGS[1],
                       origin="voluntary_guidance", basis=[auth.code], signals=signals))
    for case in signals["cases"][:4]:
        push(_candidate(_clean(case["case_name"], 120), FRAMINGS[3], origin="case_law",
                        basis=[case["code"]], signals=signals))
    for comp in signals["comparators"][:3]:
        subject = signals["keywords"][0] if signals["keywords"] else signals["title"][:80]
        push(_candidate(_clean(f"{subject} in {comp} and {signals['jurisdiction']}", 160),
                        _COMPARATOR_FRAMING, origin="comparator", basis=[f"jurisdiction:{comp}"],
                        signals=signals, comparator=comp))
    for i, kw in enumerate(signals["keywords"][:3]):
        push(_candidate(_clean(kw, 100), FRAMINGS[(i + 4) % len(FRAMINGS)],
                        origin="project_keyword",
                        basis=[f"keyword:{kw}"], signals=signals))
    # The saved profile is a researcher-supplied statement, so a framing built on it is labelled
    # as such rather than presented as a literature gap. Each interest gets a different framing,
    # which is the cheapest honest way to keep candidates from being the same question retitled.
    profile_note = ["framing derived from the saved researcher profile; "
                    "not a finding about the literature"]
    area_candidates = sorted(
        (a for a in signals.get("profile_areas", []) if isinstance(a, dict)),
        key=lambda a: (-float(a.get("weight") or 0.0), str(a.get("name") or "").lower()))
    for i, area in enumerate(area_candidates[:4]):
        subs = [s for s in (area.get("sub_interests") or []) if str(s).strip()]
        subject = _clean(subs[0] if subs else area.get("name", ""), 100)
        if not subject:
            continue
        weight = float(area.get("weight") or 0.0)
        push(_candidate(subject, FRAMINGS[(i + 1) % len(FRAMINGS)],
                        origin="researcher_profile",
                        basis=[f"profile:area:{area.get('key') or 'area'}:{subject[:50]}",
                               f"weight:{weight:g}"],
                        signals=signals, limitations=profile_note))
    profile_subjects = ([_clean(s, 100) for s in signals.get("profile_subjects", [])]
                        + [_clean(i, 100) for i in signals.get("profile_interests", [])])
    for i, subject in enumerate(profile_subjects[:4]):
        if not subject:
            continue
        push(_candidate(subject, FRAMINGS[(i + 1) % len(FRAMINGS)],
                        origin="researcher_profile",
                        basis=[f"profile:interest:{subject[:60]}"], signals=signals,
                        limitations=profile_note))
    if not out:
        push(_candidate(_clean(signals["title"], 140), FRAMINGS[5], origin="project_statement",
                       basis=["project.title"], signals=signals))

    for item in extra or []:
        subject = _clean(item.get("working_title", ""), 180)
        if not subject:
            continue
        push({
            "key": _key(subject), "working_title": subject,
            "problem_statement": _clean(item.get("problem_statement", ""), 2000),
            "friction_type": str(item.get("friction_type") or "gap")[:32],
            "origin": "researcher_input",
            "jurisdiction": str(item.get("jurisdiction") or signals["jurisdiction"])[:64],
            "comparator_jurisdictions": list(item.get("comparator_jurisdictions") or [])[:6],
            "draft_questions": [q[:300] for q in list(item.get("draft_questions") or [])[:4]],
            "interdisciplinary_links": list(item.get("interdisciplinary_links") or [])[:6],
            "basis": [str(b)[:60] for b in list(item.get("basis") or [])[:12]],
            "limitations": ["entered by a researcher; carries no evidence score of its own"],
        })

    # Top-up: cycle the framings over the project's own subject strings until the floor is met.
    # A bare project has only its own statement to draw on; the research problem is a second stored
    # sentence, and without it six framings over one title can leave the list below the floor.
    subjects = ([_clean(k, 100) for k in signals["keywords"]]
                + profile_subjects[:6]
                + [_clean(t, 100) for t in signals["themes"]]
                + [_clean(a.short_citation or a.full_citation, 100) for a in signals["authorities"][:8]]
                + [_clean(signals["title"], 100)]
                + [_clean(signals.get("research_problem") or "", 100)]
                + [_clean(signals.get("short_title") or "", 100)])
    subjects = [s for s in subjects if s]
    cursor = 0
    while len(out) < MIN_CANDIDATES and subjects:
        subject = subjects[cursor % len(subjects)]
        framing = FRAMINGS[(cursor + len(out)) % len(FRAMINGS)]
        push(_candidate(subject, framing, origin="signal_derived_framing",
                        basis=[f"subject:{subject[:60]}"], signals=signals))
        cursor += 1
        if cursor > 200:  # subjects exhausted; stop rather than loop forever
            break
    return out


def rank_candidates(candidates: list[dict], signals: dict) -> list[dict]:
    for cand in candidates:
        cand["scores"] = score_candidate(cand, signals)
        cand["composite"] = composite_of(cand["scores"])
        cand["existing_question"] = (
            cand["working_title"].strip().lower() in signals["existing_question_texts"])
    candidates.sort(key=lambda c: (-c["composite"], c["working_title"]))
    for i, cand in enumerate(candidates, start=1):
        cand["rank"] = i
    return candidates


# --------------------------------------------------------------------- persistence


def _subject_text(cand: dict) -> str:
    return str(cand.get("working_title") or "")[:2000]


def generate(session: Session, project_id: int, *, persist: bool = True,
             extra: list[dict] | None = None, model_used: str = "deterministic",
             note: str = "") -> dict:
    """Score candidate topics from project records and (optionally) store them.

    Re-running keeps rows a human has decided: ``status != PROPOSED`` rows survive, and a candidate
    with the same title is updated in place rather than duplicated.
    """
    signals = collect_signals(session, project_id)
    candidates = rank_candidates(seed_candidates(signals, extra), signals)
    if persist:
        by_title = {r.working_title.strip().lower()[:180]: r for r in session.scalars(
            select(models.TopicCandidate).where(
                models.TopicCandidate.project_id == project_id)).all()}
        for cand in candidates:
            row = by_title.get(cand["working_title"].strip().lower()[:180])
            if row is None:
                row = models.TopicCandidate(
                    project_id=project_id,
                    code=project_service.next_code(session, models.TopicCandidate, project_id, "topic"),
                    status=TopicStatus.PROPOSED.value,
                )
                session.add(row)
                by_title[cand["working_title"].strip().lower()[:180]] = row
            row.working_title = _subject_text(cand)
            row.problem_statement = cand.get("problem_statement", "")
            row.friction_type = str(cand.get("friction_type", "gap"))[:32]
            row.origin = str(cand.get("origin", "signal"))[:48]
            row.jurisdiction = str(cand.get("jurisdiction", signals["jurisdiction"]))[:64]
            row.comparator_jurisdictions = cand.get("comparator_jurisdictions", [])
            row.draft_questions = cand.get("draft_questions", [])
            row.interdisciplinary_links = cand.get("interdisciplinary_links", [])
            row.scores = cand.get("scores", {})
            row.composite = float(cand.get("composite", 0.0))
            row.rank = int(cand.get("rank", 0))
            row.basis = cand.get("basis", [])
            row.limitations = cand.get("limitations", [])
            row.model_used = str(model_used)[:96]
            row.generation_note = _clean(note, 500)
            row.generated_at = utc_now()
        session.flush()

    for key in ("sources", "authorities"):
        signals.pop(key, None)
    return {
        "project_id": project_id,
        "rubric_weights": TOPIC_RUBRIC,
        "rubric_note": RUBRIC_NOTE,
        "candidates": candidates,
        "candidate_count": len(candidates),
        "floor": MIN_CANDIDATES,
        "floor_met": len(candidates) >= MIN_CANDIDATES,
        "signals": signals,
        "model_used": model_used,
        "note": ("candidates are assembled from this project's own rows; a score is an ordering "
                 "aid, not a claim that the topic is unexamined"),
    }


def candidate_row(row: models.TopicCandidate) -> dict:
    return {
        "id": row.id,
        "code": row.code,
        "working_title": row.working_title,
        "problem_statement": row.problem_statement,
        "friction_type": row.friction_type,
        "origin": row.origin,
        "jurisdiction": row.jurisdiction,
        "comparator_jurisdictions": list(row.comparator_jurisdictions or []),
        "draft_questions": list(row.draft_questions or []),
        "interdisciplinary_links": list(row.interdisciplinary_links or []),
        "scores": dict(row.scores or {}),
        "composite": float(row.composite or 0.0),
        "rank": int(row.rank or 0),
        "basis": list(row.basis or []),
        "limitations": list(row.limitations or []),
        "status": str(row.status or ""),
        "decided_by": row.decided_by,
        "decided_at": "" if row.decided_at is None else row.decided_at.isoformat(),
        "decision_note": row.decision_note,
        "promoted_question_id": row.promoted_question_id,
        "model_used": row.model_used,
        "generation_note": row.generation_note,
        "generated_at": "" if row.generated_at is None else row.generated_at.isoformat(),
        "is_sample_data": bool(row.is_sample_data),
    }


def list_topics(session: Session, project_id: int, *, status: str | None = None,
                limit: int = 60) -> list[dict]:
    stmt = (select(models.TopicCandidate)
            .where(models.TopicCandidate.project_id == project_id)
            .order_by(models.TopicCandidate.composite.desc(), models.TopicCandidate.id))
    if status:
        stmt = stmt.where(models.TopicCandidate.status == status)
    return [candidate_row(r) for r in session.scalars(stmt.limit(limit)).all()]


def get_topic(session: Session, project_id: int, code: str) -> models.TopicCandidate | None:
    return session.scalar(select(models.TopicCandidate).where(
        models.TopicCandidate.project_id == project_id,
        models.TopicCandidate.code == str(code)))


def decide(session: Session, project_id: int, code: str, *, approve: bool,
           actor: str, actor_kind: str, note: str = "") -> dict:
    """A researcher's verdict on a candidate. An automated signer is refused."""
    if actor_kind != "USER":
        raise VerificationDenied(
            "topic selection is an authorial decision: it requires a named human actor, and this "
            f"call came from a {actor_kind or 'UNNAMED'} signer")
    row = get_topic(session, project_id, code)
    if row is None:
        raise ValueError(f"no topic candidate {code} in this project")
    before = {"status": str(row.status), "decided_by": row.decided_by}
    row.status = TopicStatus.APPROVED.value if approve else TopicStatus.REJECTED.value
    row.decided_by = actor
    row.decided_at = utc_now()
    row.decision_note = _clean(note, 2000)
    session.flush()
    # The gate record is the durable, queryable form of the same decision, so the approvals API and
    # the topic list cannot drift apart. request_approval only ever writes PENDING; decide_approval
    # is what moves it, and that function refuses a non-human signer on its own.
    approval = project_service.request_approval(
        session, project_id, "TOPIC_SELECTION",
        title=f"Topic {row.code}: {'approved' if approve else 'rejected'}",
        detail=row.working_title[:500], subject_type="topic_candidate", subject_id=row.code,
        payload={"composite": row.composite, "scores": row.scores,
                 "origin": row.origin, "basis": row.basis},
        requested_by=actor)
    project_service.decide_approval(session, approval.id, approve=approve,
                                    decided_by=actor, note=note, actor_kind=actor_kind)
    project_service.audit(session, project_id, "topic.decided", "topic_candidate", row.code,
                          before=before, after={"status": row.status, "note": row.decision_note,
                                                "approval_id": approval.id},
                          actor=actor, actor_kind=actor_kind)
    return candidate_row(row)


def promote(session: Session, project_id: int, code: str, *, actor: str,
            actor_kind: str) -> dict:
    """Turn an approved topic into a research question. Human-only, and it says so."""
    if actor_kind != "USER":
        raise VerificationDenied(
            "a research question states what a project undertakes to answer; only a named human "
            "may add one")
    row = get_topic(session, project_id, code)
    if row is None:
        raise ValueError(f"no topic candidate {code} in this project")
    if str(row.status) != TopicStatus.APPROVED.value:
        raise VerificationDenied(
            f"topic {row.code} is {row.status}; approve it as a human actor before promoting it")
    qcode = project_service.next_code(session, models.ResearchQuestion, project_id, "question")
    question = models.ResearchQuestion(
        project_id=project_id, code=qcode, question=row.working_title[:2000],
        question_type="doctrinal", jurisdiction=row.jurisdiction,
        rationale=(f"Promoted from topic {row.code} (score {row.composite}/5, origin {row.origin}); "
                   f"basis: {', '.join(row.basis or []) or 'project statement'}")[:2000],
        priority=1, status="OPEN", answer_state=ApprovalState.PENDING,
    )
    session.add(question)
    session.flush()
    row.promoted_question_id = question.id
    project_service.audit(session, project_id, "topic.promoted", "topic_candidate", row.code,
                          after={"question_code": qcode}, actor=actor, actor_kind=actor_kind)
    return {"topic": row.code, "question": qcode, "question_id": question.id}


def summary(session: Session, project_id: int) -> dict:
    tally = dict(session.execute(
        select(models.TopicCandidate.status, func.count(models.TopicCandidate.id))
        .where(models.TopicCandidate.project_id == project_id)
        .group_by(models.TopicCandidate.status)).all())
    best = session.scalar(select(func.max(models.TopicCandidate.composite))
                          .where(models.TopicCandidate.project_id == project_id))
    return {"count": sum(tally.values()), "by_status": tally,
            "top_composite": round(float(best or 0.0), 2)}
