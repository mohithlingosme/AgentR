"""The research protocol: fifteen named fields, generated from project records, approved by a human.

Why this module exists: a manuscript that never states its method is unfalsifiable, and a platform
that fills a protocol with fluent text is worse than one that leaves a field blank. So each field
carries ``state`` — ``derived`` when real rows support it, ``needs_input`` when they do not — and
``basis``, the record codes it was built from. A blank field is reported in ``missing_fields``
instead of being written around.

Versioning: every material change writes a new ``ResearchProtocol`` row with ``version + 1`` and
moves ``is_current``. The old versions stay readable, because a protocol that silently rewrites its
own history is not a protocol.
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.enums import ApprovalGate, ApprovalState, TopicStatus
from legalresearch.domain.timeutils import utc_now
from legalresearch.evidence.ledger import VerificationDenied
from legalresearch.orchestration import workflow as wf
from legalresearch.planning import topics as topic_service
from legalresearch.providers import registry as provider_registry
from legalresearch.services import projects as project_service

#: The field contract. Order is the order a reviewer reads the document in.
PROTOCOL_FIELDS: tuple[tuple[str, str], ...] = (
    ("research_problem", "Research problem"),
    ("research_questions", "Research questions"),
    ("objectives", "Objectives"),
    ("hypothesis", "Working hypothesis (to test, not to assert)"),
    ("scope_and_exclusions", "Scope and exclusions"),
    ("jurisdictions_and_comparators", "Jurisdictions and comparators"),
    ("methodology", "Methodology"),
    ("source_plan", "Source plan and provider state"),
    ("screening_criteria", "Inclusion and exclusion criteria"),
    ("evidence_and_verification_plan", "Evidence and verification plan"),
    ("legal_analysis_plan", "Legal analysis plan"),
    ("timeline_and_stages", "Stage plan and checkpoints"),
    ("risks_and_limitations", "Risks and limitations"),
    ("ethics_and_data_handling", "Ethics, confidentiality and data handling"),
    ("output_and_citation_format", "Output format and citation style"),
)
FIELD_LABELS = dict(PROTOCOL_FIELDS)
FIELD_NAMES = [name for name, _ in PROTOCOL_FIELDS]

HYPOTHESIS_STATEMENT = (
    "The framework named in this project is a hypothesis to test. Nothing in the collected "
    "material has yet established it, and the platform will not state it as a conclusion."
)


def _text(value: Any, limit: int = 4000) -> str:
    return str(value or "").strip()[:limit]


#: What :func:`_bullets` writes when there is nothing to list. A field holding only this is *not*
#: supported by records, so ``_field`` treats it as blank rather than letting it read as ``derived``.
EMPTY_BULLETS = "(none recorded yet)"

DEFAULT_EMPTY_REASON = "no recorded row supports this field yet; it needs the researcher's own words"


def _bullets(items: list[str], limit: int = 24) -> str:
    kept = [_text(i, 400) for i in items if _text(i)]
    return "\n".join(f"- {i}" for i in kept[:limit]) or EMPTY_BULLETS


def _field(value: str, basis: list[str], *, needs_input: bool = False,
           reason: str = "") -> dict:
    """One protocol field, labelled by whether the record set actually supports what it says.

    Two ways to be unsupported: nothing to write, or something written that no row stands behind.
    The second is the dangerous one — a confidently worded paragraph of boilerplate reads as
    evidence to a reviewer, so a field with no ``basis`` is reported as needing input either way.
    """
    text = _text(value)
    kept_basis = [b for b in basis if b][:16]
    unsupported = not text or text == EMPTY_BULLETS or not kept_basis
    return {
        "label": "",  # filled by the caller so labels stay in one place
        "value": text,
        "basis": kept_basis,
        "state": "needs_input" if needs_input or unsupported else "derived",
        "why_empty": (_text(reason, 400) or DEFAULT_EMPTY_REASON) if unsupported else "",
    }


# --------------------------------------------------------------------- generation


def build_fields(session: Session, project: models.ResearchProject,
                 settings=None) -> tuple[dict, list[str]]:
    """Fill each protocol field from stored rows. Returns (fields, missing_field_names)."""
    from legalresearch.config import get_settings

    settings = settings or get_settings()
    pid = project.id
    signals = topic_service.collect_signals(session, pid)
    questions = list(session.scalars(
        select(models.ResearchQuestion).where(models.ResearchQuestion.project_id == pid)
        .order_by(models.ResearchQuestion.priority, models.ResearchQuestion.code)).all())
    # A topic the human approved is itself an authorial decision on the question to answer. Without
    # this fallback the one-click journey produces a protocol that cannot state what it is for,
    # because promoting a topic writes a ResearchQuestion row and promotion is human-only.
    approved_topic = session.scalar(
        select(models.TopicCandidate).where(
            models.TopicCandidate.project_id == pid,
            models.TopicCandidate.status == TopicStatus.APPROVED.value)
        .order_by(models.TopicCandidate.decided_at.desc()).limit(1))
    question_lines = [f"{q.code}: {q.question}" for q in questions]
    question_basis = [q.code for q in questions]
    if not question_lines and approved_topic is not None:
        question_lines = [f"{approved_topic.code}: {approved_topic.working_title}"]
        question_basis = [approved_topic.code]
    objective_lines = [f"Answer {q.code}" for q in questions]
    if not objective_lines and approved_topic is not None:
        objective_lines = [f"Answer the question approved as topic {approved_topic.code}"]
    steps = wf.build_workflow()
    providers = provider_registry.provider_status(settings)
    themes = signals["themes"]

    fields: dict[str, dict] = {}
    fields["research_problem"] = _field(
        project.research_problem or project.abstract or "",
        [f"project:{project.code}"],
        reason="the project has no research problem recorded; write it before the plan means anything")

    fields["research_questions"] = _field(
        _bullets(question_lines),
        question_basis,
        reason="no research question has been recorded or promoted from a topic candidate")

    # The researcher's own purposes, stated in the profile and quoted here as what they said rather
    # than as what the corpus supports. A project objective and a career objective are different
    # claims, so they are listed apart instead of merged into one undifferentiated set.
    from legalresearch.services.profile import OBJECTIVE_KINDS

    profile_objectives = signals.get("profile_objectives") or {}
    objective_bits = list(objective_lines)
    objective_basis = (question_basis[:6]
                       + (["thesis_statement"] if _text(project.thesis_statement) else []))
    for kind, label in OBJECTIVE_KINDS:
        stated = profile_objectives.get(kind)
        if not isinstance(stated, dict):
            continue
        note = " ".join(str(stated.get("note") or "").split())[:200]
        priority = float(stated.get("priority") or 0.0)
        objective_bits.append(
            f"Researcher's stated purpose — {label} (priority {priority:g}/10)"
            + (f": {note}" if note else ""))
        objective_basis.append(f"profile:objective:{kind}")

    fields["objectives"] = _field(
        _bullets(objective_bits
                 + (["Establish which recorded instrument governs each proposition relied on"]
                    if signals["authority_count"] else [])
                 + (["Test the working hypothesis against the collected corpus"]
                    if _text(project.thesis_statement) else [])),
        objective_basis,
        reason="objectives follow from the research questions; none are recorded yet")

    fields["hypothesis"] = _field(
        (_text(project.thesis_statement, 1500) + "\n\n" + HYPOTHESIS_STATEMENT)
        if _text(project.thesis_statement) else "",
        ["project.thesis_statement", f"thesis_state={project.thesis_state}"],
        reason="no thesis statement on file; a protocol should not invent one")

    # The profile's own split, read before the scope so the same statements feed both the exclusions
    # and the jurisdiction list. The flat `jurisdictions` field is the union the write path computes,
    # so it is only quoted when the researcher never filled the split.
    profile_primary = list(signals.get("profile_primary_jurisdictions") or [])
    profile_comparators = list(signals.get("profile_comparator_jurisdictions") or [])

    scope_bits = [f"Primary jurisdiction: {project.jurisdiction}"]
    if signals["comparators"]:
        scope_bits.append(f"Comparators: {', '.join(signals['comparators'])}")
    if profile_primary:
        scope_bits.append("Researcher's stated primary jurisdictions: "
                          + ", ".join(profile_primary))
    if profile_comparators:
        scope_bits.append("Researcher's stated comparator jurisdictions: "
                          + ", ".join(profile_comparators))
    if not (profile_primary or profile_comparators) and signals.get("profile_jurisdictions"):
        scope_bits.append("Researcher profile jurisdictions on record: "
                          + ", ".join(signals["profile_jurisdictions"]))
    if project.cut_off_date:
        scope_bits.append(f"Material collected up to {project.cut_off_date.isoformat()}")
    scope_bits.append("Excluded: any source whose full text this platform could not reach, and any "
                      "conclusion that rests on a claim still marked unverified")
    scope_basis = ["project.jurisdiction", "project.comparator_jurisdictions",
                   "project.cut_off_date"]
    if profile_primary:
        scope_basis.append("profile:primary_jurisdictions")
    if profile_comparators:
        scope_basis.append("profile:comparator_jurisdictions")
    if signals.get("profile_jurisdictions"):
        scope_basis.append("profile:jurisdictions")
    fields["scope_and_exclusions"] = _field(_bullets(scope_bits), scope_basis)

    juris_lines = [f"{project.jurisdiction} (primary)"] + [
        f"{c} (comparator)" for c in signals["comparators"]]
    juris_basis = ["project.jurisdiction"] + [f"comparator:{c}" for c in signals["comparators"]]
    if profile_primary:
        juris_lines.append("Researcher's stated primary jurisdictions (starting scope, not a "
                           "restriction): " + ", ".join(profile_primary))
        juris_basis.append("profile:primary_jurisdictions")
    if profile_comparators:
        juris_lines.append("Researcher's stated comparator jurisdictions: "
                           + ", ".join(profile_comparators))
        juris_basis.append("profile:comparator_jurisdictions")
    if not (profile_primary or profile_comparators) and signals.get("profile_jurisdictions"):
        juris_lines.append("Researcher profile jurisdictions (starting scope, not a restriction): "
                           + ", ".join(signals["profile_jurisdictions"]))
        juris_basis.append("profile:jurisdictions")
    fields["jurisdictions_and_comparators"] = _field(_bullets(juris_lines), juris_basis)

    method_bits = []
    if signals.get("profile_methodologies"):
        method_bits.append("Researcher's stated methodologies: "
                           + ", ".join(signals["profile_methodologies"]))
    profile_languages = list(signals.get("profile_languages") or [])
    profile_skills = list(signals.get("profile_skills") or [])
    if profile_languages:
        # Named against the screen rather than left as a biography line: the default screen drops
        # non-English records, so a stated language changes what a plan may honestly propose.
        method_bits.append("Languages the researcher reads sources in: "
                           + ", ".join(profile_languages)
                           + " (the default screen excludes non-English records; widen it for a "
                             "project that needs another language)")
    if profile_skills:
        method_bits.append("Skills the researcher says they can apply: "
                           + ", ".join(profile_skills))
    if signals.get("profile_technology_interests"):
        method_bits.append("Technology interests recorded in the profile: "
                           + ", ".join(signals["profile_technology_interests"][:6]))
    if signals.get("profile_financial_interests"):
        method_bits.append("Financial/regulatory interests recorded in the profile: "
                           + ", ".join(signals["profile_financial_interests"][:6]))
    if signals["source_count"]:
        method_bits.append(f"Doctrinal and qualitative analysis over {signals['source_count']} "
                           f"collected records ({signals['by_kind'].get('SCHOLARLY_PUBLICATION', 0)} "
                           "scholarly, "
                           f"{signals['by_kind'].get('PRIMARY_LEGAL_AUTHORITY', 0)} primary legal)")
    if themes:
        method_bits.append("Thematic synthesis across the clusters already recorded: "
                           + ", ".join(themes[:6]))
    if signals["authority_count"]:
        method_bits.append("Statutory reading against captured provision text where available "
                           f"({signals['primary_authority_count']} primary authorities, "
                           f"{signals['unconfirmed_authority_count']} whose in-force status is not "
                           "confirmed)")
    if signals["case_count"]:
        method_bits.append(f"Case-law treatment review over {signals['case_count']} recorded "
                           f"decisions ({signals['analysed_case_count']} with an analysed ratio)")
    if signals["comparators"]:
        method_bits.append("Functionalist comparison: same problem, different instrument, in "
                           + " and ".join(signals["comparators"]))
    method_basis = [f"library:{project.code}"] + [t for t in themes[:4]]
    if signals.get("profile_methodologies"):
        method_basis.append("profile:methodologies")
    if profile_languages:
        method_basis.append("profile:languages")
    if profile_skills:
        method_basis.append("profile:skills")
    fields["methodology"] = _field(
        _bullets(method_bits),
        method_basis,
        reason="no records yet, so no method can be described beyond what a researcher would add")

    provider_lines = [f"- {p.get('label', p.get('id', '?'))}: "
                      f"{p.get('cost_class', 'FREE')}"
                      f"{' (key configured)' if p.get('key_configured') else ''}"
                      f"{'' if p.get('enabled') else ' — disabled'}"
                      for p in providers] if providers else []
    fields["source_plan"] = _field(
        "\n".join(provider_lines)
        + ("\n\nPaid providers are "
           + ("ENABLED" if settings.allow_paid_apis else "disabled")
           + "; offline mode is "
           + ("on" if settings.offline_mode else "off")
           + ". Model backend: " + str(settings.llm_backend) + "."),
        [str(p.get("id", "")) for p in providers][:12],
        reason="the provider registry returned nothing to describe")

    from legalresearch.literature.screening import (
        FINANCE_AI_SIGNALS, LEGAL_SIGNALS, REMEDIY_SIGNALS, ScreeningCriteria,
    )

    crit = ScreeningCriteria()
    fields["screening_criteria"] = _field(_bullets([
        f"Include records matching the project's subject signals (legal, AI/finance, remedy terms) "
        f"with a relevance score of at least {crit.min_score:g}",
        f"Year window: {crit.year_from} onward"
        + (f" to {crit.year_to}" if crit.year_to else " (no upper bound)"),
        f"Abstract required: {crit.require_abstract}; non-English excluded: "
        f"{crit.exclude_non_english}",
        "Exclude: a secondary summary kept in place of the primary authority it describes",
        "Exclude: a record whose only connection to the question is a keyword in its title",
        f"Screening term groups on file: {len(LEGAL_SIGNALS)} legal, "
        f"{len(FINANCE_AI_SIGNALS)} technology/finance, {len(REMEDIY_SIGNALS)} remedy",
    ]), ["literature.screening.ScreeningCriteria"])

    verified_sources = int(session.scalar(
        select(func.count(models.ResearchSource.id)).where(
            models.ResearchSource.project_id == pid,
            models.ResearchSource.verification_status == "VERIFIED")) or 0)
    claim_count = int(session.scalar(
        select(func.count(models.ExtractedClaim.id))
        .where(models.ExtractedClaim.project_id == pid)) or 0)
    fields["evidence_and_verification_plan"] = _field(_bullets([
        "Every proposition that carries the argument becomes a claim row linked to the source and "
        "pinpoint that support it.",
        "A claim stays NOT_VERIFIED until a named human marks it; the platform cannot make that mark",
        "Quotations are checked against captured text, not against a search snippet",
        f"Currently recorded: {signals['source_count']} sources ({verified_sources} verified by a "
        f"human), {claim_count} claims, {len(signals['recorded_gaps'])} gaps",
    ]), ["claim_evidence", "verification_status"])

    fields["legal_analysis_plan"] = _field(_bullets([
        "Identify the instrument that governs each element of the argument before drafting that "
        "element.",
        f"Report in-force status as stored, not assumed: {signals['unconfirmed_authority_count']} "
        "authorities in this project are not confirmed against the official source.",
        "Where readings conflict, report the conflict and leave it for the "
        "DISPUTED_INTERPRETATION_SETTLED gate.",
    ]), [a.code for a in signals["authorities"][:8]])

    stage_lines = []
    if steps:
        tally: dict[str, int] = {}
        for st in steps:
            tally[st.stage.value] = tally.get(st.stage.value, 0) + 1
        stage_lines = [f"{i}. {stage} ({n} step(s))"
                       for i, (stage, n) in enumerate(tally.items(), start=1)]
    feasibility_lines: list[str] = []
    timeline_basis = [f"workflow:{project.current_stage or ''}"]
    hours = float(signals.get("profile_weekly_hours") or 0.0)
    profile_budget = float(signals.get("profile_budget_inr") or 0.0)
    if hours > 0:
        feasibility_lines.append(
            f"Feasibility input (researcher profile): {hours:g} hours/week stated as available; "
            "the stage plan above is not automatically compressed or stretched to fit it")
        timeline_basis.append("profile:weekly_hours")
    if profile_budget > 0:
        feasibility_lines.append(
            f"Feasibility input (researcher profile): budget ceiling INR {profile_budget:g} per "
            f"paper; project envelope {project.currency} {project.budget_max_inr:g}. Venue "
            "matching treats the lower of the two as the effective ceiling")
        timeline_basis.append("profile:budget_inr")
    profile_database = list(signals.get("profile_database_access") or [])
    profile_hardware = list(signals.get("profile_hardware_constraints") or [])
    profile_models = list(signals.get("profile_model_constraints") or [])
    if profile_database:
        feasibility_lines.append(
            "Feasibility input (researcher profile): database access on record — "
            + ", ".join(profile_database) + ". A source plan that depends on a subscription not "
            "listed here is a gap to resolve, not something to assume")
        timeline_basis.append("profile:database_access")
    if profile_hardware:
        feasibility_lines.append(
            "Feasibility input (researcher profile): equipment stated as available — "
            + ", ".join(profile_hardware) + ". Corpus-scale computation is bounded by this, not by "
            "what a method section could claim")
        timeline_basis.append("profile:hardware_constraints")
    if profile_models:
        feasibility_lines.append(
            "Feasibility input (researcher profile): model constraints the researcher set — "
            + ", ".join(profile_models) + ". Confidential text leaves the machine only through an "
            "approved upload gate")
        timeline_basis.append("profile:model_constraints")
    if feasibility_lines:
        stage_lines = stage_lines + feasibility_lines
    fields["timeline_and_stages"] = _field(
        _bullets(stage_lines or ["no workflow definition could be read"]),
        timeline_basis,
        reason="" if stage_lines else "the workflow definition is unreadable")

    risk_lines = _bullets([
        f"{signals['full_text_count']}/{signals['source_count']} collected records have captured "
        "text; the rest are metadata the argument cannot quote from.",
        "Free sources only: absence of a hit is not absence of literature, and the originality "
        "finding carries that limit on its face.",
        f"{len(signals['unreliable_providers'])} provider(s) errored or were blocked for this "
        "project, so coverage is uneven in a way the counts above show."
        if signals['unreliable_providers'] else
        "No provider errored or was blocked in the last collection report; a missing hit still "
        "means none of the free sources returned it.",
        "Legal in-force status is reported as stored; nothing here is legal advice.",
    ])
    fields["risks_and_limitations"] = _field(risk_lines,
                                            [f"library:{project.code}"], reason="")

    fields["ethics_and_data_handling"] = _field(_bullets([
        "No human participants are involved in desk research of this kind; if the project adds "
        "them, the HUMAN_SUBJECTS gate must be approved first.",
        "Uploaded documents stay on this machine and are labelled confidential by default; nothing "
        "leaves to an external model unless EXTERNAL_MODEL_UPLOAD is approved and configured.",
        f"Text to an external model is currently "
        f"{'allowed' if settings.allow_manuscript_text_to_external_llm else 'not allowed'}"
        f" and the backend is {settings.llm_backend}.",
    ]), ["settings.allow_manuscript_text_to_external_llm", "settings.llm_backend"])

    fmt = getattr(project, "settings_overrides", {}) or {}
    fields["output_and_citation_format"] = _field(_bullets([
        f"Citation style: {fmt.get('citation_style', 'OSCOLA')} (configurable per export)",
        f"Currency and budget ceiling: {project.currency} {project.budget_max_inr:g}",
        "Export formats available: DOCX, Markdown, plain text, plus the submission package",
    ]), ["project.settings_overrides", "project.budget_max_inr"])

    missing = [name for name in FIELD_NAMES
               if fields[name]["state"] == "needs_input"]
    for name, label in PROTOCOL_FIELDS:
        fields[name]["label"] = label
    return fields, missing


def generate(session: Session, project_id: int, *, actor: str = "protocol_generator",
             actor_kind: str = "SYSTEM", settings=None, note: str = "") -> dict:
    """Write a new protocol version from current records. Never approves it."""
    project = session.get(models.ResearchProject, project_id)
    if project is None:
        raise ValueError(f"project {project_id} not found")
    fields, missing = build_fields(session, project, settings=settings)
    top = list(session.scalars(
        select(models.TopicCandidate).where(models.TopicCandidate.project_id == project_id)
        .order_by(models.TopicCandidate.composite.desc()).limit(5)).all())
    if top:
        fields["research_questions"]["basis"].extend(t.code for t in top[:5])
    version = int(session.scalar(
        select(func.max(models.ResearchProtocol.version))
        .where(models.ResearchProtocol.project_id == project_id)) or 0) + 1
    for row in session.scalars(select(models.ResearchProtocol).where(
            models.ResearchProtocol.project_id == project_id,
            models.ResearchProtocol.is_current.is_(True))).all():
        row.is_current = False
    protocol_row = models.ResearchProtocol(
        project_id=project_id,
        code=project_service.next_code(session, models.ResearchProtocol, project_id, "protocol"),
        version=version,
        title=_text(project.title, 500),
        fields=fields,
        missing_fields=missing,
        source_records=[f"project:{project.code}"] + [t.code for t in top[:5]],
        state=ApprovalState.PENDING,
        is_current=True,
        generated_by=f"{actor}:{actor_kind}"[:96],
        limitations=[
            "generated from recorded rows; a field marked needs_input has no evidence behind it",
            "approval is a human act: this function cannot produce an APPROVED protocol",
        ],
        gate="RESEARCH_PROTOCOL",
        edited_by=actor,
        edited_at=utc_now(),
    )
    if note:
        protocol_row.decision_note = _text(note, 2000)
    session.add(protocol_row)
    session.flush()
    project_service.request_approval(
        session, project_id, "RESEARCH_PROTOCOL",
        title=f"Research protocol {protocol_row.code} (version {version})",
        detail=(f"{len(FIELD_NAMES) - len(missing)} of {len(FIELD_NAMES)} fields are supported by "
                f"recorded rows; {len(missing)} need a researcher's input"),
        subject_type="protocol", subject_id=protocol_row.code,
        payload={"version": version, "missing_fields": missing,
                 "generated_by": protocol_row.generated_by},
        requested_by=actor)
    project_service.audit(session, project_id, "protocol.generated", "research_protocol",
                          protocol_row.code, after={"version": version,
                                                    "missing_fields": missing},
                          actor=actor, actor_kind=actor_kind)
    return protocol_dict(protocol_row)


def current(session: Session, project_id: int) -> models.ResearchProtocol | None:
    return session.scalar(
        select(models.ResearchProtocol)
        .where(models.ResearchProtocol.project_id == project_id,
               models.ResearchProtocol.is_current.is_(True))
        .order_by(models.ResearchProtocol.version.desc()))


def get(session: Session, project_id: int, code: str) -> models.ResearchProtocol | None:
    return session.scalar(select(models.ResearchProtocol).where(
        models.ResearchProtocol.project_id == project_id,
        models.ResearchProtocol.code == str(code)))


def history(session: Session, project_id: int, limit: int = 20) -> list[dict]:
    rows = session.scalars(
        select(models.ResearchProtocol)
        .where(models.ResearchProtocol.project_id == project_id)
        .order_by(models.ResearchProtocol.version.desc()).limit(limit)).all()
    return [{"id": r.id, "code": r.code, "version": r.version, "state": str(r.state),
             "is_current": bool(r.is_current), "generated_by": r.generated_by,
             "edited_by": r.edited_by, "approved_by": r.approved_by,
             "missing_fields": list(r.missing_fields or []),
             "updated_at": "" if r.updated_at is None else r.updated_at.isoformat()}
            for r in rows]


def protocol_dict(row: models.ResearchProtocol) -> dict:
    fields = dict(row.fields or {})
    return {
        "id": row.id,
        "code": row.code,
        "version": int(row.version or 0),
        "title": row.title,
        "state": str(row.state),
        "is_current": bool(row.is_current),
        "field_order": FIELD_NAMES,
        "field_labels": FIELD_LABELS,
        "fields": fields,
        "filled": len(FIELD_NAMES) - len(list(row.missing_fields or [])),
        "missing_fields": list(row.missing_fields or []),
        "source_records": list(row.source_records or []),
        "generated_by": row.generated_by,
        "edited_by": row.edited_by,
        "edited_at": "" if row.edited_at is None else row.edited_at.isoformat(),
        "approved_by": row.approved_by,
        "approved_at": "" if row.approved_at is None else row.approved_at.isoformat(),
        "decision_note": row.decision_note,
        "limitations": list(row.limitations or []),
        "gate": row.gate,
        "settled_only_by_human": True,
        "is_sample_data": bool(row.is_sample_data),
        "note": ("a protocol states method; it does not certify it. Every field carries the rows "
                 "it was derived from, or says it needs input"),
    }


def edit(session: Session, project_id: int, code: str, *, changes: dict, actor: str,
         actor_kind: str, note: str = "") -> dict:
    """Apply a researcher's edits as a new version.

    An automated caller may *generate* a protocol but may not edit one: the fields describe the
    method a researcher is about to be held to, so a machine rewriting them — especially clearing a
    ``needs_input`` marker — would quietly change the promise on the record.
    """
    if actor_kind != "USER":
        raise VerificationDenied(
            "the protocol describes the method a researcher is accountable for; edits require a "
            f"named human actor, and this came from a {actor_kind or 'UNNAMED'} signer")
    row = get(session, project_id, code)
    if row is None:
        raise ValueError(f"no protocol {code} in this project")
    allowed = {k: v for k, v in (changes or {}).items() if k in FIELD_NAMES}
    rejected = [k for k in (changes or {}) if k not in FIELD_NAMES]
    if not allowed:
        raise ValueError(f"no recognised protocol fields in the edit; expected {FIELD_NAMES}")
    base = dict(row.fields or {})
    version = int(session.scalar(
        select(func.max(models.ResearchProtocol.version))
        .where(models.ResearchProtocol.project_id == project_id)) or 0) + 1
    for name, value in allowed.items():
        entry = dict(base.get(name) or {})
        entry["label"] = FIELD_LABELS[name]
        entry["value"] = _text(value if isinstance(value, str) else json.dumps(value, indent=2), 6000)
        entry["state"] = "human_written"
        entry["basis"] = list(dict.fromkeys((entry.get("basis") or []) + [f"edited_by:{actor}"]))[:16]
        entry["why_empty"] = ""
        base[name] = entry
    missing = [n for n in FIELD_NAMES if (base.get(n) or {}).get("state") == "needs_input"]
    for prior in session.scalars(select(models.ResearchProtocol).where(
            models.ResearchProtocol.project_id == project_id,
            models.ResearchProtocol.is_current.is_(True))).all():
        prior.is_current = False
    new = models.ResearchProtocol(
        project_id=project_id,
        code=project_service.next_code(session, models.ResearchProtocol, project_id, "protocol"),
        version=version, title=row.title, fields=base, missing_fields=missing,
        source_records=list(dict.fromkeys((row.source_records or [])
                                          + [f"protocol:{row.code}"]))[:40],
        state=ApprovalState.PENDING, is_current=True,
        generated_by=row.generated_by,
        edited_by=actor, edited_at=utc_now(),
        limitations=list(row.limitations or []) + [
            f"version {version} contains human edits to {', '.join(sorted(allowed))}"],
        gate="RESEARCH_PROTOCOL",
        decision_note=_text(note, 2000),
        is_sample_data=bool(row.is_sample_data),
    )
    session.add(new)
    session.flush()
    project_service.request_approval(
        session, project_id, "RESEARCH_PROTOCOL",
        title=f"Research protocol {new.code} (version {version})",
        detail="edited by a human; needs a human approval before it is the plan of record",
        subject_type="protocol", subject_id=new.code,
        payload={"version": version, "edited_fields": sorted(allowed), "rejected_keys": rejected,
                 "missing_fields": missing},
        requested_by=actor)
    project_service.audit(session, project_id, "protocol.edited", "research_protocol", new.code,
                          before={"version": row.version, "code": row.code},
                          after={"version": version, "edited_fields": sorted(allowed),
                                 "rejected_keys": rejected},
                          actor=actor, actor_kind=actor_kind,
                          note=_text(note, 500))
    out = protocol_dict(new)
    out["rejected_keys"] = rejected
    out["supersedes"] = row.code
    return out


def approve(session: Session, project_id: int, code: str, *, approve: bool, actor: str,
            actor_kind: str, note: str = "") -> dict:
    """A human marks the protocol as the plan of record. That is all it does."""
    if actor_kind != "USER":
        raise VerificationDenied(
            "a protocol is approved by the researcher who will be answerable for it; an automated "
            "signer is refused")
    row = get(session, project_id, code)
    if row is None:
        raise ValueError(f"no protocol {code} in this project")
    row.state = ApprovalState.APPROVED if approve else ApprovalState.REJECTED
    row.approved_by = actor
    row.approved_at = utc_now()
    row.decision_note = _text(note, 2000) or row.decision_note
    session.flush()
    # The newest request for this version, not merely an open one: a researcher who changes their
    # mind has made a second decision, and the first one has to keep its own signer and timestamp.
    newest = session.scalar(select(models.ApprovalRecord)
                            .where(models.ApprovalRecord.project_id == project_id,
                                   models.ApprovalRecord.gate == ApprovalGate.RESEARCH_PROTOCOL,
                                   models.ApprovalRecord.subject_type == "protocol",
                                   models.ApprovalRecord.subject_id == row.code)
                            .order_by(models.ApprovalRecord.id.desc()))
    if newest is None or str(newest.state) != str(row.state):
        # Without this the two views of the same decision disagree: the protocol row would read
        # REJECTED while the gate list still showed the earlier APPROVED. request_approval reuses a
        # PENDING row and opens a fresh one otherwise, so the ledger ends on the verdict on the row.
        reopened = project_service.request_approval(
            session, project_id, "RESEARCH_PROTOCOL",
            title=f"Research protocol {row.code} (version {row.version}) "
                  f"{'approved' if approve else 'rejected'}",
            detail=(f"{actor} reconsidered version {row.version}; the earlier request stays on the "
                    "record with its own signer and timestamp"),
            subject_type="protocol", subject_id=row.code,
            payload={"version": int(row.version or 0),
                     "reconsidered": newest is not None
                                     and str(newest.state) != ApprovalState.PENDING.value,
                     "superseded_verdict": str(newest.state) if newest is not None else ""},
            requested_by=actor)
        project_service.decide_approval(session, reopened.id, approve=approve,
                                        decided_by=actor, note=note, actor_kind=actor_kind)
    project_service.audit(session, project_id,
                          "protocol.approved" if approve else "protocol.rejected",
                          "research_protocol", row.code,
                          after={"state": str(row.state), "missing_fields": row.missing_fields},
                          actor=actor, actor_kind=actor_kind)
    out = protocol_dict(row)
    out["effect_of_approving"] = ("the protocol is recorded as the plan this project works to; "
                                  "nothing is run, contacted or spent by approving it")
    out["does_not_do"] = ("it does not verify a claim, does not authorise a paid call and does not "
                          "start a pipeline run")
    return out


def markdown(row: models.ResearchProtocol) -> str:
    data = protocol_dict(row)
    lines = [f"# Research protocol — {data['title']}",
             "",
             f"Version {data['version']} · state `{data['state']}` · generated by "
             f"`{data['generated_by']}`",
             ""]
    for name in data["field_order"]:
        entry = data["fields"].get(name) or {}
        lines.append(f"## {entry.get('label') or name}")
        lines.append("")
        if entry.get("state") == "needs_input":
            lines.append(f"> **Needs the researcher's input.** {entry.get('why_empty', '')}".strip())
            lines.append("")
        lines.append(entry.get("value") or "_(blank)_")
        if entry.get("basis"):
            lines.append("")
            lines.append(f"_Derived from: {', '.join(entry['basis'])}_")
        lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("Approving this protocol is a human act. The platform does not treat it as settled "
                 "until a named researcher decides the `RESEARCH_PROTOCOL` gate.")
    return "\n".join(lines)
