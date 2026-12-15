"""Deterministic fit scores between a project's recorded research profile and a CFP.

Python computes every component; the API returns the arithmetic and the sentences behind it. An
unknown field scores *less* and is named as a limitation — it is never treated as a match. These
scores are about fit, not legitimacy: ``legitimacy_state`` is a separate field and a high fit
cannot lift it.
"""
from __future__ import annotations

import re
from datetime import datetime
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models

WEIGHTS = {
    "topic_relevance": 25,
    "method_type_fit": 15,
    "jurisdiction_fit": 15,
    "audience_fit": 10,
    "word_fit": 10,
    "eligibility_fit": 10,
    "deadline_fit": 10,
    "preference_fit": 5,
}

STOP = set("""a an and are as at be by for from has have in into is it its of on or that the
their this to was were will with paper papers research legal law study studies analysis
proposal proposals call calls issue issues journal volume special""".split())


def _tokens(text: str) -> set[str]:
    return {word for word in re.findall(r"[a-z][a-z\-]{2,}", (text or "").lower())
            if word not in STOP}


def build_profile(session: Session, project: models.ResearchProject) -> dict:
    """Everything the project has on record, without inventing what it lacks."""
    topic = session.scalar(select(models.TopicCandidate).where(
        models.TopicCandidate.project_id == project.id,
        models.TopicCandidate.status == "APPROVED").order_by(models.TopicCandidate.id.desc()))
    protocol = session.scalar(select(models.ResearchProtocol).where(
        models.ResearchProtocol.project_id == project.id,
        models.ResearchProtocol.is_current.is_(True)).order_by(models.ResearchProtocol.id.desc()))
    questions = [q.question for q in session.scalars(select(models.ResearchQuestion).where(
        models.ResearchQuestion.project_id == project.id)).all() if q.question]
    fields = dict(protocol.fields or {}) if protocol is not None else {}
    text_parts = [
        project.title or "", project.research_problem or "", " ".join(project.keywords or []),
        topic.working_title if topic is not None else "",
        topic.problem_statement if topic is not None else "",
        " ".join(str(v) for v in (topic.draft_questions or [])) if topic is not None else "",
        " ".join(questions[:6]),
        " ".join(str(fields.get(name) or "") for name in (
            "research_questions", "objectives", "legal_analysis_plan", "methodology",
            "scope", "expected_contribution")),
    ]
    overrides = dict(project.settings_overrides or {})
    prefs = dict(overrides.get("cfp_preferences") or {})
    target_words = int(prefs.get("target_words") or 8000)
    return {
        "text": " ".join(part for part in text_parts if part),
        "tokens": _tokens(" ".join(part for part in text_parts if part)),
        "jurisdiction": project.jurisdiction or "",
        "comparators": [str(v) for v in (project.comparator_jurisdictions or [])],
        "keywords": [str(k) for k in (project.keywords or [])],
        "target_words": max(1000, target_words),
        "preferred_types": [str(v).upper() for v in (prefs.get("preferred_types") or [])],
        "preferred_jurisdictions": [str(v) for v in (prefs.get("jurisdictions") or [])],
        "open_to_early_career": bool(prefs.get("early_career")),
    }


def _component(score: float, reason: str, *, limit: float) -> dict:
    return {"score": round(max(0.0, min(score, limit)), 1), "max": limit, "reason": reason}


def _as_datetime(value) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            return None
    return None


def score(project, opportunity, profile: dict, *, now: datetime | None = None) -> dict:
    now = now or datetime.utcnow()
    opp_text = " ".join(str(opportunity.get(key) or "") for key in (
        "title", "theme", "organiser", "publisher", "venue", "eligibility",
        "word_limit_text", "abstract_limit_text", "formatting_notes", "ai_policy",
        "originality_policy", "procedure", "fees", "citation_style"))
    opp_text += " " + " ".join(str(v) for v in (opportunity.get("subthemes") or []))
    opp_text += " " + " ".join(str(v) for v in (opportunity.get("subject_areas") or []))
    opp_text += " " + " ".join(str(v) for v in (opportunity.get("keywords") or []))
    opp_tokens = _tokens(opp_text)
    prof_tokens = profile["tokens"]
    overlap = prof_tokens & opp_tokens
    denominator = max(8, min(18, len(prof_tokens)))
    coverage = min(1.0, len(overlap) / denominator) if prof_tokens else 0.0
    topic_relevance = _component(
        WEIGHTS["topic_relevance"] * coverage,
        (f"{len(overlap)} research term(s) overlap: {', '.join(sorted(overlap)[:8])}"
         if overlap else "no research term from the project appears in the call"),
        limit=WEIGHTS["topic_relevance"])

    opp_type = str(opportunity.get("opportunity_type") or "UNKNOWN").upper()
    type_points = {"LAW_JOURNAL": 9, "SPECIAL_ISSUE": 9, "CONFERENCE": 8, "SYMPOSIUM": 8,
                   "EDITED_VOLUME": 8, "BOOK_CHAPTER": 7, "WORKSHOP": 7,
                   "UNIVERSITY_CALL": 6, "COMPETITION": 5}.get(opp_type, 3)
    method_tokens = {"doctrinal", "empirical", "comparative", "theoretical", "qualitative",
                     "quantitative", "case", "statutory", "policy"}
    method_overlap = method_tokens & opp_tokens
    method_points = 6 if method_overlap else 3
    method_type = _component(
        type_points + method_points,
        f"{opp_type.replace('_', ' ').lower()} format"
        + (f"; method terms present: {', '.join(sorted(method_overlap))}" if method_overlap
           else "; the call states no method requirement"),
        limit=WEIGHTS["method_type_fit"])

    jurisdiction_text = opp_text.lower()
    own = (profile["jurisdiction"] or "").lower()
    offenders = [j for j in profile["comparators"] if j and j.lower() in jurisdiction_text]
    own_hit = bool(own and own in jurisdiction_text)
    if own_hit and offenders:
        jurisdiction_points, jurisdiction_reason = 15, (
            f"mentions {profile['jurisdiction']} and comparator(s) {', '.join(offenders)}")
    elif own_hit:
        jurisdiction_points, jurisdiction_reason = 12, f"mentions {profile['jurisdiction']}"
    elif offenders:
        jurisdiction_points, jurisdiction_reason = 9, (
            f"mentions comparator jurisdiction(s) {', '.join(offenders)}")
    elif re.search(r"\binternational\b|\bglobal\b|\bcomparative\b", jurisdiction_text):
        jurisdiction_points, jurisdiction_reason = 6, "framed internationally, not jurisdiction-specific"
    elif profile["jurisdiction"]:
        jurisdiction_points, jurisdiction_reason = 2, "no stated jurisdiction match"
    else:
        jurisdiction_points, jurisdiction_reason = 0, "the project records no jurisdiction"
    jurisdiction_fit = _component(jurisdiction_points, jurisdiction_reason,
                                  limit=WEIGHTS["jurisdiction_fit"])

    audience_hits = sorted(set(re.findall(
        r"\b(academics?|scholars?|researchers?|practitioners?|policymakers?|students?|"
        r"early[- ]career|judges?|lawyers?)\b", opp_text, re.I)))
    if not audience_hits:
        audience_points, audience_reason = 4, "the page does not state its audience"
    elif profile.get("open_to_early_career") and any(
            "student" in hit.lower() or "early" in hit.lower() for hit in audience_hits):
        audience_points, audience_reason = 10, f"audience includes {', '.join(audience_hits)}"
    else:
        audience_points, audience_reason = 7, f"audience named as {', '.join(audience_hits[:4])}"
    audience_fit = _component(audience_points, audience_reason, limit=WEIGHTS["audience_fit"])

    target = int(profile["target_words"])
    low, high = opportunity.get("word_limit_min"), opportunity.get("word_limit_max")
    if high is None and low is None:
        word_points, word_reason = 4, "the call states no word limit; length fit is unknown"
    else:
        low = int(low or 1000)
        high = int(high or low)
        if low <= target <= high:
            word_points, word_reason = 10, f"target {target:,} words is inside {low:,}–{high:,}"
        else:
            distance = min(abs(target - low), abs(target - high))
            word_points = max(0, 10 - min(10, distance / max(500, target / 4)))
            word_reason = f"target {target:,} words is outside {low:,}–{high:,}"
    word_fit = _component(word_points, word_reason, limit=WEIGHTS["word_fit"])

    eligibility_text = str(opportunity.get("eligibility") or "")
    if not eligibility_text:
        eligibility_points = 4
        eligibility_reason = "eligibility is not stated on the page"
    elif re.search(r"open to (all|any)|all (scholars|researchers)", eligibility_text, re.I):
        eligibility_points, eligibility_reason = 10, "eligibility is open"
    elif re.search(r"student|early[- ]career|doctoral|phd", eligibility_text, re.I):
        eligibility_points, eligibility_reason = (
            8 if profile.get("open_to_early_career") else 5,
            "eligibility is early-career/student; the profile does not record that status")
    else:
        eligibility_points, eligibility_reason = 7, "eligibility is stated; read the quoted line"
    eligibility_fit = _component(eligibility_points, eligibility_reason,
                                 limit=WEIGHTS["eligibility_fit"])

    deadline = _as_datetime(opportunity.get("deadline"))
    if deadline is None:
        deadline_points, deadline_reason = 4, "no parseable deadline; check the call"
    else:
        days = (deadline - now).days
        if days >= 30:
            deadline_points, deadline_reason = 10, f"{days} day(s) remain"
        elif days >= 14:
            deadline_points, deadline_reason = 8, f"{days} day(s) remain"
        elif days >= 7:
            deadline_points, deadline_reason = 6, f"{days} day(s) remain"
        elif days > 0:
            deadline_points, deadline_reason = 4, f"only {days} day(s) remain"
        else:
            deadline_points, deadline_reason = 0, "the stated deadline has passed"
    deadline_fit = _component(deadline_points, deadline_reason, limit=WEIGHTS["deadline_fit"])

    preference_points = 0.0
    preference_reasons: list[str] = []
    if opp_type in profile["preferred_types"]:
        preference_points += 3
        preference_reasons.append(f"{opp_type.replace('_', ' ').lower()} is a preferred format")
    jurisdiction_pref = profile["preferred_jurisdictions"]
    if jurisdiction_pref and any(j.lower() in jurisdiction_text for j in jurisdiction_pref):
        preference_points += 2
        preference_reasons.append("matches a preferred jurisdiction")
    preference_fit = _component(preference_points,
                                "; ".join(preference_reasons) or "no stated preference matched",
                                limit=WEIGHTS["preference_fit"])

    components = {
        "topic_relevance": topic_relevance,
        "method_type_fit": method_type,
        "jurisdiction_fit": jurisdiction_fit,
        "audience_fit": audience_fit,
        "word_fit": word_fit,
        "eligibility_fit": eligibility_fit,
        "deadline_fit": deadline_fit,
        "preference_fit": preference_fit,
    }
    total = round(sum(part["score"] for part in components.values()), 1)
    limitations = [f"{name.replace('_', ' ')}: {part['reason']}"
                   for name, part in components.items()
                   if part["score"] < part["max"] * 0.6]
    return {
        "total": total,
        "max": sum(WEIGHTS.values()),
        "weights": dict(WEIGHTS),
        "components": components,
        "reasons": [f"{name.replace('_', ' ')} {part['score']}/{part['max']}: {part['reason']}"
                    for name, part in components.items()],
        "limitations": limitations,
        "legitimacy_separate": True,
        "note": ("a fit score is not a legitimacy or indexing assessment; never invent acceptance "
                 "rates, impact factors, review times or guarantees"),
    }


__all__ = ["WEIGHTS", "build_profile", "score"]
