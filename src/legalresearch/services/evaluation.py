"""Offline, deterministic evaluation harness for the frozen scoring and policy surfaces.

The harness runs a versioned suite of small frozen expectations with no network, no model call
and no spend. It persists an ``EvaluationRun`` row so a proposed change can point at a candidate
run and be compared with the previous completed run of the same suite (see
``services.governance.propose_change``).

A suite is never a quality claim about scholarship; it is a regression fence around the
deterministic rules the product promises not to drift silently.
"""
from __future__ import annotations

import math
import statistics
import time
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.timeutils import utc_now

SUITE = "core"
SUITE_VERSION = "core-1"


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


# ------------------------------------------------------------------ topic scoring fixtures

def _topic_signals(**overrides: Any) -> dict:
    base = {
        "source_count": 12,
        "authority_count": 3,
        "case_count": 1,
        "full_text_count": 6,
        "primary_authority_count": 4,
        "unreliable_providers": [],
        "recorded_gaps": [{"confidence": 0.7}],
        "profile_areas": [],
        "profile_avoid_areas": [],
        "profile_subjects": [],
        "profile_interests": [],
        "existing_question_texts": [],
    }
    base.update(overrides)
    return base


def _candidate(title: str = "Algorithmic accountability in Indian credit scoring",
               basis: list[str] | None = None) -> dict:
    return {"working_title": title, "problem_statement": "Regulatory gap analysis",
            "basis": basis or ["subject:algorithmic accountability"], "sources": []}


def _task_topic_rubric_frozen(session: Session) -> None:
    from legalresearch.planning import topics

    expected = {"significance": 0.25, "feasibility": 0.20, "originality_room": 0.20,
                "data_access": 0.15, "profile_fit": 0.20}
    _assert(topics.TOPIC_RUBRIC == expected, f"rubric drifted: {topics.TOPIC_RUBRIC}")
    _assert(abs(sum(topics.TOPIC_RUBRIC.values()) - 1.0) < 1e-9, "rubric does not sum to 1")
    _assert(topics.MIN_CANDIDATES == 10, "minimum candidate floor drifted")


def _task_topic_profile_fit_high(session: Session) -> None:
    from legalresearch.planning import topics

    signals = _topic_signals(profile_areas=[{
        "name": "AI and technology", "weight": 10.0,
        "sub_interests": ["algorithmic accountability"],
    }])
    out = topics._profile_fit(_candidate(), signals)
    _assert(out["value"] == 5.0, f"expected 5.0, got {out['value']}")
    _assert("weight 10/10" in out["inputs"], "inputs must state the weight used")


def _task_topic_profile_fit_weight_scaling(session: Session) -> None:
    from legalresearch.planning import topics

    signals = _topic_signals(profile_areas=[{
        "name": "AI and technology", "weight": 5.0,
        "sub_interests": ["algorithmic accountability"],
    }])
    out = topics._profile_fit(_candidate(), signals)
    _assert(out["value"] == 2.5, f"expected 2.5 at weight 5, got {out['value']}")


def _task_topic_profile_fit_avoid(session: Session) -> None:
    from legalresearch.planning import topics

    signals = _topic_signals(profile_areas=[{"name": "AI and technology", "weight": 10.0,
                                             "sub_interests": ["algorithmic accountability"]}],
                             profile_avoid_areas=["credit scoring"])
    out = topics._profile_fit(_candidate(), signals)
    _assert(out["value"] == 0.0, f"avoided area must score 0.0, got {out['value']}")
    _assert("deprioritise" in out["inputs"], "avoid note must explain deprioritisation")


def _task_topic_profile_fit_neutral(session: Session) -> None:
    from legalresearch.planning import topics

    out = topics._profile_fit(_candidate(), _topic_signals())
    _assert(out["value"] == 2.5, f"no configured profile must be neutral 2.5, got {out['value']}")


def _task_topic_profile_fit_unmatched_floor(session: Session) -> None:
    from legalresearch.planning import topics

    signals = _topic_signals(profile_areas=[{"name": "Automobile and mobility", "weight": 10.0,
                                             "sub_interests": ["motor vehicle regulation"]}])
    out = topics._profile_fit(_candidate(), signals)
    _assert(out["value"] == 1.0, f"unmatched configured profile must floor at 1.0, got "
                                 f"{out['value']}")


def _task_topic_composite_and_rank_deterministic(session: Session) -> None:
    from legalresearch.planning import topics

    first = [{"working_title": "Zeta topic on credit scoring", "problem_statement": "p",
              "basis": ["subject:credit scoring"], "origin": "x"},
             {"working_title": "Alpha topic on credit scoring", "problem_statement": "p",
              "basis": ["subject:credit scoring"], "origin": "x"}]
    ranked_a = topics.rank_candidates([dict(c) for c in first], _topic_signals())
    ranked_b = topics.rank_candidates([dict(c) for c in first], _topic_signals())
    _assert([c["working_title"] for c in ranked_a] == [c["working_title"] for c in ranked_b],
            "ranking is not deterministic")
    _assert(ranked_a[0]["working_title"].startswith("Alpha"),
            "equal composites must tie-break on title")
    _assert([c["rank"] for c in ranked_a] == [1, 2], "ranks must be assigned in order")
    for cand in ranked_a:
        recomputed = topics.composite_of(cand["scores"])
        _assert(abs(recomputed - cand["composite"]) < 1e-9,
                "composite is not the rubric-weighted sum of subscores")


# ------------------------------------------------------------------ venue scoring fixtures

def _task_venue_weights_frozen(session: Session) -> None:
    from legalresearch.journals import discovery

    expected = {
        "scope_fit": 0.25, "topic_contribution_fit": 0.20, "method_type_fit": 0.15,
        "audience_fit": 0.10, "jurisdiction_fit": 0.10, "recent_comparables": 0.10,
        "compliance_fit": 0.05, "preferences_fit": 0.05,
    }
    _assert(discovery.MATCH_WEIGHTS == expected,
            f"venue weights drifted: {discovery.MATCH_WEIGHTS}")
    _assert(len(discovery.MATCH_WEIGHTS) == 8, "venue scorer must keep exactly 8 weights")
    _assert(abs(sum(discovery.MATCH_WEIGHTS.values()) - 1.0) < 1e-9,
            "venue weights do not sum to 1")

    # `venue_assessments` rows are only comparable while the version they carry tracks the weighting.
    # An archived ranking whose scorer version survived a weight change would read as agreement.
    before = discovery.scorer_version()
    _assert(before == discovery.scorer_version(), "scorer version is not deterministic")
    saved = dict(discovery.MATCH_WEIGHTS)
    try:
        discovery.MATCH_WEIGHTS["scope_fit"] = 0.24
        discovery.MATCH_WEIGHTS["audience_fit"] = 0.11
        _assert(discovery.scorer_version() != before,
                "a weight change must move the scorer version, or archived assessments cannot be told apart")
    finally:
        discovery.MATCH_WEIGHTS.clear()
        discovery.MATCH_WEIGHTS.update(saved)
    _assert(discovery.scorer_version() == before, "scorer version did not return with the weights")


def _task_apc_parse_cases(session: Session) -> None:
    from legalresearch.journals import discovery

    _assert(discovery.parse_apc_amount("3720 USD") == (3720.0, "USD"), "USD APC parse drifted")
    _assert(discovery.parse_apc_amount("No APC") == (0.0, "INR"), "no-APC parse drifted")
    _assert(discovery.parse_apc_amount("0") == (0.0, "INR"), "zero APC parse drifted")
    amount, currency = discovery.parse_apc_amount(
        "stated to charge an APC (amount not given)")
    _assert(amount is None and currency == "", "unknown APC must stay unknown")


def _transient_journal(**overrides: Any) -> models.Journal:
    values = dict(
        project_id=0, code="EVAL-J", title="Journal of Corporate and Technology Law",
        publisher="Example Press", scope="corporate law, technology regulation, credit scoring",
        subjects=["LAW", "CORPORATE_LAW"], jurisdiction_focus="India", frequency="Quarterly",
        is_open_access=True, APC_amount="0", APC_verified=True,
        peer_review_policy="Double anonymous peer review", peer_review_basis="stated policy",
        indexing_claims=["DOAJ"], indexing_checks=[], ugc_care_note="",
        editorial_board_notes="", red_flags=[], weaknesses=[], legitimacy_state="VERIFIED_LEGITIMATE",
        verification_status="VERIFIED", shortlisted_rank=1, approval_state="PENDING",
        selected_for_submission=False, source_provider="eval", is_sample_data=True,
        notes="", match_score=0.0, match_rationale="",
    )
    values.update(overrides)
    return models.Journal(**values)


def _venue_score(journal: models.Journal, **kwargs: Any) -> dict:
    from legalresearch.journals import discovery

    params = dict(subjects=["corporate law", "technology regulation"],
                  jurisdictions=["India"],
                  text="Algorithmic accountability in Indian credit scoring regulation and "
                       "corporate governance " * 40,
                  word_count=6000, kind="LAW_REVIEW_ARTICLE", style_hint="open access",
                  venue_signal=["corporate law", "technology regulation"], preferences={},
                  remaining=500.0, research_areas=None, avoid_areas=None)
    params.update(kwargs)
    return discovery.score_journal(journal, **params)


def _task_venue_score_deterministic(session: Session) -> None:
    from legalresearch.journals import discovery

    journal = _transient_journal()
    a = _venue_score(journal)
    b = _venue_score(journal)
    _assert(a["score"] == b["score"], "venue score is not deterministic")
    _assert(a["rationale"] == b["rationale"], "venue rationale is not deterministic")
    for key in discovery.MATCH_WEIGHTS:
        _assert(key in a["components"], f"component {key} missing")
    _assert("research_area_fit" in a["components"], "supporting area fit must be reported")
    _assert("research_area_fit" not in discovery.MATCH_WEIGHTS,
            "research area fit must not become a ninth weight")
    _assert("apc_affordability" in a["components"], "APC affordability must be reported")


def _task_venue_score_integrity_penalties(session: Session) -> None:
    base = _venue_score(_transient_journal())["score"]
    questionable = _venue_score(_transient_journal(legitimacy_state="QUESTIONABLE"))
    rejected = _venue_score(_transient_journal(legitimacy_state="REJECTED"))
    _assert("LEGITIMACY_QUESTIONABLE" in questionable["flags"], "questionable flag missing")
    _assert(questionable["score"] <= round(base * 0.4, 1) + 0.1,
            "questionable legitimacy must apply the 0.4 penalty")
    _assert(rejected["score"] == 0.0 and "LEGITIMACY_REJECTED" in rejected["flags"],
            "rejected venue must score zero")


def _task_venue_area_fit_supporting(session: Session) -> None:
    journal = _transient_journal()
    matched = _venue_score(journal, research_areas=[{
        "name": "Corporate and commercial law", "weight": 10.0,
        "sub_interests": ["corporate law"]}])
    avoided = _venue_score(journal, research_areas=[{
        "name": "Corporate and commercial law", "weight": 10.0,
        "sub_interests": ["corporate law"]}], avoid_areas=["corporate law"])
    _assert(matched["components"]["research_area_fit"]["score"] == 1.0,
            "weight 10 sub-interest match should score 1.0")
    _assert(avoided["components"]["research_area_fit"]["score"] == 0.0,
            "avoided venue area must score 0.0")
    _assert(matched["score"] > avoided["score"],
            "area fit must affect the composite through preferences_fit")


def _task_apc_estimate_honesty(session: Session) -> None:
    from legalresearch.journals import discovery

    unknown = _transient_journal(APC_amount="stated to charge an APC (amount not given)",
                                 APC_verified=False)
    out = discovery.apc_inr_estimate(unknown)
    _assert(out["amount_inr"] is None, "unknown APC must not become a number")
    _assert("unknown, not zero" in out["note"], "unknown APC note drifted")
    usd = discovery.apc_inr_estimate(_transient_journal(APC_amount="100 USD", APC_verified=True))
    _assert(usd["amount_inr"] == 8500.0, "static USD rate table drifted")
    _assert("approx INR" in usd["note"], "estimate must be labelled approximate")


# ------------------------------------------------------------------ policy/state fixtures

def _task_legitimacy_state_vocabulary(session: Session) -> None:
    from legalresearch.journals import legitimacy

    auto = set(legitimacy.AUTOMATED_STATES)
    human = set(legitimacy.HUMAN_ONLY_STATES)
    _assert(auto == {"DISCOVERED", "UNVERIFIED", "PARTIALLY_VERIFIED", "QUESTIONABLE"},
            f"automated states drifted: {auto}")
    _assert(human == {"VERIFIED_LEGITIMATE", "REJECTED"},
            f"human-only states drifted: {human}")
    _assert(not (auto & human), "automated and human-only legitimacy states must be disjoint")
    _assert(legitimacy.NOT_CHECKED == "NOT_CHECKED", "unevaluated index marker drifted")
    _assert("UGC-CARE" in legitimacy.CANDIDATE_INDEXES and len(legitimacy.CANDIDATE_INDEXES) == 7,
            "candidate index list drifted")
    wording = legitimacy.CARE_WORDING.lower()
    _assert("not an approval" in wording and "accreditation" in wording,
            "UGC-CARE care wording lost its caveat")


def _task_readiness_machine_frozen(session: Session) -> None:
    from legalresearch.services import readiness

    _assert(readiness.STATES == ("NOT_READY", "MAJOR_REVISIONS", "MINOR_REVISIONS",
                                 "SUBMISSION_READY"), "four readiness states drifted")
    _assert(readiness.RUBRIC_VERSION == "readiness-1", "readiness rubric version drifted")
    joined = " ".join(readiness.NEVER_CLAIMED).lower()
    for phrase in ("acceptance", "impact factor", "review time", "indexing",
                   "guaranteed", "editorial interest"):
        _assert(phrase in joined, f"never-claimed list lost {phrase!r}")


def _task_profile_sanitizers(session: Session) -> None:
    from legalresearch.services import profile

    areas = profile._clean_research_areas([
        {"name": "AI and technology", "weight": 99, "sub_interests": ["a", "A", "b"]},
        {"name": "ai and technology", "weight": 4},
        {"name": "Finance", "weight": -3},
    ])
    _assert(len(areas) == 2, "duplicate area names should collapse")
    _assert(areas[0]["weight"] == 10.0 and areas[0]["sub_interests"] == ["a", "b"],
            "area weight/sub-interest cleaning drifted")
    _assert(areas[1]["weight"] == 0.0, "negative weight must clamp to 0")
    prefs = profile._clean_preferences({
        "open_access": 1, "max_apc_inr": "-1", "unknown_key": "drop me",
        "required_indexes": ["DOAJ", "doaj", "Scopus"],
    })
    _assert(prefs == {"open_access": True, "required_indexes": ["DOAJ", "Scopus"]},
            f"preference cleaning drifted: {prefs}")
    defaults = profile.DEFAULT_RESEARCH_AREAS
    _assert(len(defaults) == 4, "four default research areas must remain")


def _task_feedback_and_governance_rules(session: Session) -> None:
    from legalresearch.services import feedback, governance

    _assert(feedback.SIGNALS == ("PREFER", "AVOID", "NEUTRAL"), "feedback signals drifted")
    _assert(feedback.MIN_SAMPLES == 3, "minimum sample gate drifted")
    _assert(feedback.MAX_STEP == 0.5, "preference step cap drifted")
    _assert(governance.EVALUATION_REQUIRED <= set(governance.CHANGE_KINDS),
            "evaluation-required kinds must be valid change kinds")
    _assert({"rubric_weight", "venue_weight", "verification_rule"}
            <= governance.EVALUATION_REQUIRED, "scoring changes must require evaluation")
    version = governance.policy_version()
    _assert(version.startswith("frozen-") and version == governance.policy_version(),
            "policy version must be stable and frozen-prefixed")
    snap = governance.policy_snapshot()
    _assert(snap["topic_rubric"]["significance"] == 0.25, "policy snapshot lost topic rubric")
    _assert(len(snap["venue_weights"]) == 8, "policy snapshot lost venue weights")
    _assert(list(snap["readiness_states"]) == ["NOT_READY", "MAJOR_REVISIONS",
                                               "MINOR_REVISIONS", "SUBMISSION_READY"],
            "policy snapshot lost readiness states")


def _task_analytics_and_otel_sanitised(session: Session) -> None:
    from legalresearch.services import analytics

    overview = analytics.overview(session)
    _assert(overview["scope"]["local_only"] is True, "analytics must stay local")
    _assert(overview["scope"]["telemetry_sent"] is False, "analytics must not send telemetry")
    for section in ("tasks", "provider_calls", "model_calls", "costs", "approval_gates",
                    "flows", "research_intelligence"):
        _assert(section in overview["sections"], f"analytics section {section} missing")
    exported = analytics.otel_export(session)
    _assert(exported["local_only"] is True and exported["telemetry_sent"] is False,
            "OTel export must stay local")
    _assert(exported["contains_prompt_text"] is False
            and exported["contains_manuscript_text"] is False,
            "OTel export must not contain prompt or manuscript text")
    _assert("resourceSpans" in exported, "OTel-shaped export missing resourceSpans")


def _task_gate_vocabulary_frozen(session: Session) -> None:
    from legalresearch.domain.enums import ApprovalGate

    _assert(len(list(ApprovalGate)) == 16, "approval gate count drifted")
    for required in (ApprovalGate.TOPIC_SELECTION, ApprovalGate.RESEARCH_PROTOCOL,
                     ApprovalGate.JOURNAL_SELECTION, ApprovalGate.FINAL_MANUSCRIPT,
                     ApprovalGate.PRIMARY_AUTHORITY_REVIEW,
                     ApprovalGate.RESEARCH_GAP_AND_CONTRIBUTION):
        _assert(required.value, "required gate missing")


#: id -> (description, callable). Order is stable so results diff cleanly between runs.
TASKS: tuple[tuple[str, str, Callable[[Session], None]], ...] = (
    ("topic.rubric_frozen", "Topic rubric weights are frozen and sum to 1", _task_topic_rubric_frozen),
    ("topic.profile_fit_high", "Weight-10 sub-interest match scores 5.0 and states its weight", _task_topic_profile_fit_high),
    ("topic.profile_fit_scaling", "Weight-5 sub-interest match scores 2.5", _task_topic_profile_fit_weight_scaling),
    ("topic.profile_fit_avoid", "Avoided area scores 0.0 with deprioritise wording", _task_topic_profile_fit_avoid),
    ("topic.profile_fit_neutral", "No configured profile leaves profile_fit neutral at 2.5", _task_topic_profile_fit_neutral),
    ("topic.profile_fit_floor", "Configured but unmatched profile floors profile_fit at 1.0", _task_topic_profile_fit_unmatched_floor),
    ("topic.rank_deterministic", "Ranking, tie-break and composite are deterministic", _task_topic_composite_and_rank_deterministic),
    ("venue.weights_frozen", "Eight weighted venue factors are frozen, sum to 1 and stamp the scorer version",
     _task_venue_weights_frozen),
    ("venue.apc_parse", "APC parsing keeps unknown fees unknown", _task_apc_parse_cases),
    ("venue.score_deterministic", "Venue score reports contracts and supporting factors", _task_venue_score_deterministic),
    ("venue.integrity_penalties", "Legitimacy penalties are non-overridable", _task_venue_score_integrity_penalties),
    ("venue.area_fit_supporting", "Research-area fit is supporting, not a ninth weight", _task_venue_area_fit_supporting),
    ("venue.apc_estimate_honesty", "APC estimate is labelled approximate and keeps unknowns", _task_apc_estimate_honesty),
    ("legitimacy.vocabulary", "Automated and human-only legitimacy states are disjoint", _task_legitimacy_state_vocabulary),
    ("readiness.machine", "Four readiness states and never-claimed list are frozen", _task_readiness_machine_frozen),
    ("profile.sanitizers", "Profile area and preference sanitizers mirror the write path", _task_profile_sanitizers),
    ("governance.rules", "Feedback bounds and evaluation-gated change kinds hold", _task_feedback_and_governance_rules),
    ("analytics.local_sanitised", "Analytics and OTel export stay local and text-free", _task_analytics_and_otel_sanitised),
    ("gates.vocabulary", "Approval gate count and core gates are frozen", _task_gate_vocabulary_frozen),
)


def _next_code(session: Session) -> str:
    count = int(session.query(models.EvaluationRun).count() or 0)
    return f"EVAL-{count + 1:04d}"


def run_suite(
    session: Session,
    *,
    suite: str = SUITE,
    persist: bool = True,
    created_by: str = "evaluation_harness",
) -> dict:
    """Run the frozen offline suite; optionally persist the run for later comparison."""
    started = time.perf_counter()
    results: list[dict] = []
    for task_id, description, fn in TASKS:
        t0 = time.perf_counter()
        try:
            fn(session)
            results.append({"id": task_id, "description": description, "passed": True,
                            "error": "", "duration_ms": round((time.perf_counter() - t0) * 1000, 3)})
        except Exception as exc:  # a failed expectation is data, not a crash
            results.append({"id": task_id, "description": description, "passed": False,
                            "error": f"{type(exc).__name__}: {exc}",
                            "duration_ms": round((time.perf_counter() - t0) * 1000, 3)})
    durations = [r["duration_ms"] for r in results]
    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    failed = total - passed
    ordered = sorted(durations)
    p90 = ordered[min(len(ordered) - 1, max(0, math.ceil(0.9 * len(ordered)) - 1))] if ordered else 0.0
    summary = {
        "suite": suite,
        "suite_version": SUITE_VERSION,
        "total": total,
        "passed": passed,
        "failed": failed,
        "score": round(passed / total, 4) if total else 0.0,
        "mean_ms": round(statistics.mean(durations), 3) if durations else 0.0,
        "p90_ms": round(p90, 3),
        "total_ms": round((time.perf_counter() - started) * 1000, 3),
        "baseline_pinned": True,
        "note": ("offline deterministic regression suite; no network, no model call, no spend; "
                 "a pass is not a claim about scholarship quality"),
    }
    run_row = None
    if persist:
        run_row = models.EvaluationRun(
            code=_next_code(session),
            suite=suite,
            suite_version=SUITE_VERSION,
            status="COMPLETED",
            total=total,
            passed=passed,
            failed=failed,
            score=summary["score"],
            policy_version=_policy_version_safe(),
            metrics={k: v for k, v in summary.items() if k not in ("note",)},
            results=results,
            environment={
                "offline": True,
                "network_used": False,
                "model_called": False,
                "spend_inr": 0.0,
                "task_count": total,
                "suite_version": SUITE_VERSION,
            },
            created_by=str(created_by or "evaluation_harness")[:120],
            finished_at=utc_now(),
        )
        session.add(run_row)
        session.flush()
        summary["code"] = run_row.code
        summary["id"] = run_row.id
        summary["policy_version"] = run_row.policy_version
    return {"status": "completed" if failed == 0 else "failed",
            "summary": summary, "results": results}


def _policy_version_safe() -> str:
    try:
        from legalresearch.services import governance

        return governance.policy_version()
    except Exception:
        return ""


def run_row(row: models.EvaluationRun, include_results: bool = False) -> dict:
    out = {
        "id": row.id, "code": row.code, "suite": row.suite,
        "suite_version": row.suite_version, "status": row.status,
        "total": int(row.total or 0), "passed": int(row.passed or 0),
        "failed": int(row.failed or 0), "score": float(row.score or 0.0),
        "policy_version": row.policy_version, "metrics": dict(row.metrics or {}),
        "environment": dict(row.environment or {}), "created_by": row.created_by,
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "finished_at": row.finished_at.isoformat() if row.finished_at else "",
    }
    if include_results:
        out["results"] = list(row.results or [])
    return out


def list_runs(session: Session, *, limit: int = 20, include_results: bool = False) -> list[dict]:
    rows = session.scalars(
        select(models.EvaluationRun)
        .order_by(models.EvaluationRun.id.desc()).limit(max(1, int(limit)))).all()
    return [run_row(r, include_results=include_results) for r in rows]


__all__ = ["SUITE", "SUITE_VERSION", "TASKS", "list_runs", "run_row", "run_suite"]
