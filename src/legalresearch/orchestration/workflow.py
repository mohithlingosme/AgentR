"""The research pipeline as data: 47 steps over the 16 documented stages.

Only structure lives here. Each `Step` names a handler registered in
`legalresearch.orchestration.handlers`, so the workflow can be read — and shown in the
dashboard — without executing anything, and a handler can be replaced without touching the
dependency graph.

Three kinds of work stay visibly separate, because they can fail in different ways and
need different trust from the reader:

  DETERMINISTIC   arithmetic over rows already in the database. Safe to re-run.
  EXTERNAL_FETCH  network I/O. Rate-limited, cached, cost-checked, resumable.
  LLM_ANALYTICAL  model inference. Always has a deterministic fallback and is labelled
                  machine-generated, so a draft is never mistaken for an author's statement.
  HUMAN_APPROVAL  cannot be completed by code at all. Parks in WAITING_APPROVAL.

Approval gates are *leaves*: nothing in the research chain depends on them, so an
unapproved decision does not stall the pipeline — it stalls the act it governs (settling a
disputed interpretation, calling a manuscript final, choosing a journal, contacting an
editor, submitting, paying). That distinction is what lets the platform run unattended and
still be unable to do anything irreversible.
"""
from __future__ import annotations

from legalresearch.domain.enums import ApprovalGate, CostClass, StageId, TaskKind
from legalresearch.orchestration.engine import Step

H = TaskKind
S = StageId

# --------------------------------------------------------------------- builders


def _step(code: str, name: str, stage, kind, handler, *, agent: str = "",
          provider: str = "", cost: CostClass = CostClass.FREE, gate=None,
          depends: tuple[str, ...] = (), optional: bool = False,
          description: str = "", payload: dict | None = None,
          max_attempts: int = 3, timeout: int | None = None) -> Step:
    return Step(
        code=code, name=name, stage=stage, kind=kind, handler=handler, agent=agent,
        provider=provider, cost_class=cost, depends_on=depends, optional=optional,
        requires_approval=bool(gate), approval_gate=gate, description=description,
        payload=payload or {}, max_attempts=max_attempts,
        estimated_cost_inr=0.0,
        # Network-only work gets a tighter deadline than a local analysis step.
        timeout_seconds=timeout if timeout is not None else (
            120 if kind == TaskKind.EXTERNAL_FETCH else 600),
    )


def build_workflow(*, skip: tuple[str, ...] = ()) -> list[Step]:
    """The full pipeline. `skip` drops optional steps (used by narrow CLI runs)."""
    steps: list[Step] = [
        # ---------------------------------------------------- 1. topic discovery
        _step("S01-scope", "Confirm scope, budget envelope and provider availability",
              S.TOPIC_DISCOVERY, H.DETERMINISTIC, "S01-scope",
              description="Records what will be searched, with which providers, under which "
                          "budget. Nothing network-facing runs before this exists."),
        _step("S02-topic-scores", "Score candidate research topics transparently",
              S.TOPIC_DISCOVERY, H.LLM_ANALYTICAL, "S02-topic-scores",
              agent="topic_discovery", depends=("S01-scope",),
              description="Every topic score is published with its rubric and its inputs."),
        # ---------------------------------------------- 2. problem formulation
        _step("S03-problem", "Fix the research problem, questions and plan",
              S.PROBLEM_FORMULATION, H.LLM_ANALYTICAL, "S03-problem",
              agent="research_director", depends=("S02-topic-scores",),
              description="Writes research questions with jurisdiction and rationale, and the "
                          "delegation plan the rest of the pipeline follows."),
        _step("A01-thesis", "Accept the working thesis",
              S.PROBLEM_FORMULATION, H.HUMAN_APPROVAL, "A01-thesis",
              gate=ApprovalGate.FINAL_THESIS, depends=("S03-problem",),
              description="A thesis is the researcher's position, not the platform's. Until it "
                          "is signed off it stays PENDING and every draft says so."),
        # ------------------------------------------- 3. originality assessment
        _step("S04-pilot-search", "Pilot search to size the existing literature",
              S.ORIGINALITY_ASSESSMENT, H.EXTERNAL_FETCH, "S04-pilot-search",
              provider="openalex,crossref,doaj", depends=("S03-problem",),
              description="A small, bounded first round: enough to judge overlap without "
                          "spending the request ceiling before the plan is settled."),
        _step("S05-originality", "Assess originality against the collected corpus",
              S.ORIGINALITY_ASSESSMENT, H.LLM_ANALYTICAL, "S05-originality",
              agent="originality_position", depends=("S04-pilot-search",),
              description="Dimension scores with stated evidence, limitations and an explicit "
                          "refusal to issue an originality certificate. The finding is the engine's; "
                          "the agent only restates the contribution it can support."),
        _step("A02-originality", "Confirm the originality conclusion",
              S.ORIGINALITY_ASSESSMENT, H.HUMAN_APPROVAL, "A02-originality",
              gate=ApprovalGate.ORIGINALITY_CONCLUSION, depends=("S05-originality",),
              description="The machine reports overlap; only a person may declare a gap novel."),
        # ---------------------------------------------- 4. literature discovery
        _step("S06-search-plan", "Write the search strategy into the record",
              S.LITERATURE_DISCOVERY, H.DETERMINISTIC, "S06-search-plan",
              depends=("S05-originality",),
              description="Query strings, providers, dates and result counts are the methods "
                          "section of the review; they are stored, not remembered."),
        _step("S07-discovery", "Search scholarly and legal repositories",
              S.LITERATURE_DISCOVERY, H.EXTERNAL_FETCH, "S07-discovery",
              provider="openalex,crossref,doaj,semantic_scholar,arxiv,internet_archive",
              depends=("S06-search-plan",),
              description="Normalisation and duplicate resolution happen on the way in; a "
                          "second copy of a work is never created."),
        _step("S08-enrich", "Complete bibliographic fields from DOI lookups",
              S.LITERATURE_DISCOVERY, H.EXTERNAL_FETCH, "S08-enrich",
              depends=("S07-discovery",), optional=True,
              description="Fills empty fields only. Never overwrites a recorded value and never "
                          "changes a verification status."),
        # ------------------------------------------------ 5. literature screening
        _step("S09-screening", "Screen records against stated criteria",
              S.LITERATURE_SCREENING, H.DETERMINISTIC, "S09-screening",
              depends=("S07-discovery",),
              description="Include/exclude/defer with the matched terms and score kept per "
                          "record, so the screening table can be rebuilt."),
        _step("S10-dedup-review", "Report near-duplicate records for a human decision",
              S.LITERATURE_SCREENING, H.DETERMINISTIC, "S10-dedup-review",
              depends=("S09-screening",),
              description="Merging two records is destructive to provenance, so candidates are "
                          "listed with evidence and merged by the researcher."),
        # ------------------------------------------------- 6. citation network
        _step("S11-citation-harvest", "Retrieve reference lists for screened works",
              S.CITATION_NETWORK, H.EXTERNAL_FETCH, "S11-citation-harvest",
              depends=("S09-screening",), optional=True,
              description="Only references a provider actually returned are stored. An "
                          "unmatched reference stays unmatched and is reported as such."),
        _step("S11b-fulltext", "Find and extract openly available full text",
              S.LITERATURE_DISCOVERY, H.EXTERNAL_FETCH, "S11b-fulltext",
              depends=("S09-screening",), optional=True,
              description="Full-text discovery and extraction: an open copy is downloaded and "
                          "chunked with page/section locators. A paywalled record is marked "
                          "paywalled and stays abstract-only; no paywall is circumvented."),
        _step("S12-citation-network", "Analyse the citation network",
              S.CITATION_NETWORK, H.DETERMINISTIC, "S12-citation-network",
              depends=("S09-screening",),
              description="Foundational works, bridges, clusters and retrieval targets — with "
                          "the unresolved count alongside, never hidden."),
        # ------------------------------------------------ 7. statutory research
        _step("S13-legal-discovery", "Collect statutory and regulatory instruments",
              S.STATUTORY_RESEARCH, H.EXTERNAL_FETCH, "S13-legal-discovery",
              provider="india_code,e_gazette,rbi,sebi,ibbi,mca,meity",
              agent="indian_legal_research", depends=("S03-problem",),
              description="Official sources first. Binding law, commentary and voluntary "
                          "guidance are separated on the way in, with the reasons recorded."),
        _step("S14-provisions", "Extract section-level provisions from captured text",
              S.STATUTORY_RESEARCH, H.DETERMINISTIC, "S14-provisions",
              depends=("S13-legal-discovery",),
              description="Provision text is a literal substring of what was retrieved, with a "
                          "locator. Nothing is paraphrased into a section."),
        _step("S15-legal-status", "Check status, amendments and commencement",
              S.STATUTORY_RESEARCH, H.DETERMINISTIC, "S15-legal-status",
              depends=("S14-provisions",),
              description="Every row starts UNKNOWN/NOT_VERIFIED: an amendment is a fact about "
                          "the world that a person must confirm against the Gazette."),
        _step("A03-disputes", "Settle any disputed legal interpretation",
              S.STATUTORY_RESEARCH, H.DETERMINISTIC, "A03-disputes",
              depends=("S15-legal-status",),
              description="Parks only when conflicts or disputed readings were actually found; "
                          "otherwise it records that none were on record."),
        # ------------------------------------------------- 8. case law analysis
        _step("S16-case-discovery", "Locate judgments on the provisions in issue",
              S.CASE_LAW_ANALYSIS, H.EXTERNAL_FETCH, "S16-case-discovery",
              provider="supreme_court,high_court,courtlistener",
              agent="case_law_analyst", depends=("S15-legal-status",),
              description="A judgment without a source URL is not recorded at all."),
        _step("S17-case-analysis", "Analyze ratio, obiter, bench and treatment",
              S.CASE_LAW_ANALYSIS, H.LLM_ANALYTICAL, "S17-case-analysis",
              agent="case_law_analyst", depends=("S16-case-discovery",),
              description="Analysis fields are marked machine-derived; an unread judgment keeps "
                          "ratio_decidendi empty rather than invented."),
        _step("S18-case-treatment", "Build the precedent-treatment matrix",
              S.CASE_LAW_ANALYSIS, H.DETERMINISTIC, "S18-case-treatment",
              depends=("S17-case-analysis",),
              description="Hierarchy, bench strength and later-treatment signals, each with the "
                          "text fragment it was inferred from."),
        # ---------------------------------------------- 9. comparative research
        _step("S19-comparators", "Select and justify comparator jurisdictions",
              S.COMPARATIVE_RESEARCH, H.LLM_ANALYTICAL, "S19-comparators",
              agent="comparative_research", depends=("S14-provisions", "S18-case-treatment"),
              description="Selection is argued from legal family, shared institutions and the "
                          "functional equivalent, not from interesting legislation."),
        _step("S20-foreign-instruments", "Retrieve the foreign primary instruments",
              S.COMPARATIVE_RESEARCH, H.EXTERNAL_FETCH, "S20-foreign-instruments",
              provider="eur_lex,sso_legislation,mas", depends=("S19-comparators",),
              optional=True,
              description="Foreign law is recorded as never binding in India, whatever its "
                          "status at home."),
        _step("S21-comparison-depth", "Grade each comparison for superficiality",
              S.COMPARATIVE_RESEARCH, H.DETERMINISTIC, "S21-comparison-depth",
              depends=("S19-comparators",),
              description="Enforcement, remedies and institutional structure carry weight; a "
                          "law-only comparison is flagged as law-only."),
        # ---------------------------------------------- 10. methodology selection
        _step("S22-methodology", "Choose the methodology and its limits",
              S.METHODOLOGY_SELECTION, H.LLM_ANALYTICAL, "S22-methodology",
              agent="research_director", depends=("S09-screening", "S19-comparators"),
              description="If the chosen method needs human subjects, the run stops at the "
                          "HUMAN_SUBJECTS gate instead of collecting anything."),
        # ------------------------------------------------ 11. literature synthesis
        _step("S23-themes", "Classify the corpus into themes",
              S.LITERATURE_SYNTHESIS, H.DETERMINISTIC, "S23-themes",
              depends=("S09-screening",),
              description="Theme assignment records the keywords that fired, so a reader can "
                          "disagree with a bucket."),
        _step("S24-evidence", "Extract claims and attach evidence with locators",
              S.LITERATURE_SYNTHESIS, H.LLM_ANALYTICAL, "S24-evidence",
              agent="evidence_auditor", depends=("S23-themes", "S17-case-analysis"),
              description="AI-extracted findings are labelled AI_EXTRACTION and stay "
                          "distinguishable from an author's own statement. The auditor reports which "
                          "claims have no locator; it cannot verify any of them."),
        _step("S25-ledger", "Produce the evidence ledger and gap report",
              S.LITERATURE_SYNTHESIS, H.DETERMINISTIC, "S25-ledger",
              depends=("S24-evidence",),
              description="Claims with no supporting source are listed as unsupported rather "
                          "than quietly dropped."),
        _step("S26-synthesis", "Synthesise the literature into findings",
              S.LITERATURE_SYNTHESIS, H.LLM_ANALYTICAL, "S26-synthesis",
              agent="academic_literature", depends=("S25-ledger", "S21-comparison-depth"),
              description="Structured as answers to the registered research questions."),
        # ----------------------------------------------------- 12. legal analysis
        _step("S27-argument-map", "Challenge the assembled position",
              S.LEGAL_ANALYSIS, H.LLM_ANALYTICAL, "S27-argument-map",
              agent="critical_review",
              depends=("S26-synthesis", "S18-case-treatment", "S15-legal-status"),
              description="The critical reviewer is the one agent that exists to disagree; its "
                          "objections are carried into the draft, not suppressed."),
        # ------------------------------------------------- 13. manuscript drafting
        _step("S28-draft", "Draft the manuscript sections",
              S.MANUSCRIPT_DRAFTING, H.LLM_ANALYTICAL, "S28-draft",
              agent="scholarly_writing", depends=("S27-argument-map", "S22-methodology"),
              description="Citations are markers resolved from the ledger at export. Text the "
                          "evidence does not support stays flagged as needing author input."),
        _step("S29-citation-integrity", "Check every citation against the evidence ledger",
              S.MANUSCRIPT_DRAFTING, H.DETERMINISTIC, "S29-citation-integrity",
              depends=("S28-draft",),
              description="Unresolved markers, unsupported claims, missing pinpoints and "
                          "unverified authorities are itemised before anything is exported."),
        _step("S30-privacy", "Confirm no confidential text left the machine",
              S.MANUSCRIPT_DRAFTING, H.DETERMINISTIC, "S30-privacy",
              depends=("S28-draft",),
              description="Uploads are confidential by default; an external model needs the "
                          "EXTERNAL_MODEL_UPLOAD approval to receive any text."),
        _step("A04-final-manuscript", "Approve the manuscript as final",
              S.MANUSCRIPT_DRAFTING, H.HUMAN_APPROVAL, "A04-final-manuscript",
              gate=ApprovalGate.FINAL_MANUSCRIPT,
              depends=("S29-citation-integrity", "S32-revisions"),
              description="Code may produce a candidate version; only a person may call it final."),
        # --------------------------------------------------------- 14. peer review
        _step("S31-peer-review", "Referee-style review of the draft",
              S.PEER_REVIEW, H.LLM_ANALYTICAL, "S31-peer-review",
              agent="peer_review", depends=("S29-citation-integrity",),
              description="Recommendation with novelty, methodology and coverage assessed "
                          "against the ledger, not against prose fluency."),
        _step("S32-revisions", "Turn the review into a revision checklist",
              S.PEER_REVIEW, H.DETERMINISTIC, "S32-revisions",
              depends=("S31-peer-review", "S27-argument-map"),
              description="Blocking items first, each pointing at the claim or section to fix."),
        # ----------------------------------------------------- 15. journal discovery
        _step("S33-journal-discovery", "Find candidate venues",
              S.JOURNAL_DISCOVERY, H.EXTERNAL_FETCH, "S33-journal-discovery",
              agent="journal_discovery", provider="doaj,openalex,crossref",
              depends=("S31-peer-review",),
              description="Scope match, APC and indexing claims are collected as claims to be "
                          "verified, with the source of each."),
        _step("S34-journal-verify", "Verify ISSN, indexing and publisher identity",
              S.JOURNAL_DISCOVERY, H.EXTERNAL_FETCH, "S34-journal-verify",
              depends=("S33-journal-discovery",), optional=True,
              description="An ISSN lookup and a per-index check with coverage dates. A journal "
                          "is never described as indexed without the exact record."),
        _step("S35-shortlist", "Rank the shortlist and record the caveats",
              S.JOURNAL_DISCOVERY, H.DETERMINISTIC, "S35-shortlist",
              depends=("S33-journal-discovery",),
              description="UGC-CARE is reported as a listed/cleared distinction, never as an "
                          "approval of the journal."),
        _step("A05-journal", "Select the submission journal",
              S.JOURNAL_DISCOVERY, H.HUMAN_APPROVAL, "A05-journal",
              gate=ApprovalGate.JOURNAL_SELECTION, depends=("S35-shortlist",),
              description="Venue choice is an authorial and financial decision; the platform "
                          "recommends and stops."),
        # -------------------------------------------- 16. publication preparation
        _step("S36-package", "Prepare the submission package locally",
              S.PUBLICATION_PREPARATION, H.DETERMINISTIC, "S36-package",
              depends=("S35-shortlist", "A04-final-manuscript"),
              description="Files, cover-letter draft and checklist written to the outputs "
                          "directory. Nothing is transmitted."),
        _step("S37-exports", "Export manuscript, bibliography and evidence ledger",
              S.PUBLICATION_PREPARATION, H.DETERMINISTIC, "S37-exports",
              depends=("S29-citation-integrity", "S31-peer-review"),
              description="DOCX/Markdown/RIS/BibTeX plus the network graph, each carrying the "
                          "verification state of what it cites. Drafts export; approval only "
                          "changes what a file is called."),
        _step("S38-run-report", "Write the run report, cost statement and pending decisions",
              S.PUBLICATION_PREPARATION, H.DETERMINISTIC, "S38-run-report",
              depends=("S37-exports", "S32-revisions", "S35-shortlist"),
              description="What ran, what was fetched, what it cost, what is still unverified "
                          "and what is waiting on a human."),
        _step("A06-contact-editor", "Approve contacting an editor",
              S.PUBLICATION_PREPARATION, H.HUMAN_APPROVAL, "A06-contact-editor",
              gate=ApprovalGate.CONTACT_EDITOR, depends=("S36-package",),
              description="Outbound communication is irreversible in practice; the platform "
                          "drafts and waits."),
        _step("A07-submit", "Approve submission of the paper",
              S.PUBLICATION_PREPARATION, H.HUMAN_APPROVAL, "A07-submit",
              gate=ApprovalGate.SUBMIT_PAPER, depends=("A06-contact-editor",),
              description="No code path submits a manuscript. This gate records the author's own "
                          "decision after they have submitted it themselves."),
        _step("A08-payment", "Approve any publication fee",
              S.PUBLICATION_PREPARATION, H.HUMAN_APPROVAL, "A08-payment",
              gate=ApprovalGate.MAKE_PAYMENT, depends=("A07-submit",), optional=True,
              description="The platform never pays. An APC is a human transaction, recorded "
                          "afterwards in the cost ledger."),
    ]
    return [s for s in steps if s.code not in set(skip)]


WORKFLOW_NAME = "legal-research-pipeline"


def run_pipeline(session, project_id: int, *, steps: list[Step] | None = None,
                 run_name: str = WORKFLOW_NAME, max_steps: int = 200,
                 halt_on_block: bool = False, only: str = "",
                 settings=None, actor: str = "orchestrator") -> dict:
    """Plan and execute the pipeline, then return the summary.

    `halt_on_block` defaults to False: an unapproved gate parks *its* branch while the rest
    of the research continues, which is what "runs unattended, cannot act irreversibly" means.
    """
    from legalresearch.orchestration import handlers  # registers handlers on import
    from legalresearch.orchestration.engine import Orchestrator, project_lock

    handlers  # noqa: B018 - the import is the point
    with project_lock(project_id):
        orchestrator = Orchestrator(
            session, project_id, steps or build_workflow(), run_name=run_name,
            settings=settings, max_steps=max_steps, halt_on_block=halt_on_block, actor=actor)
        orchestrator.plan()
        return orchestrator.run(only=only)


def workflow_overview(steps: list[Step] | None = None) -> list[dict]:
    from legalresearch.orchestration.engine import steps_overview

    return steps_overview(steps or build_workflow())


def gates_in_workflow(steps: list[Step] | None = None) -> list[dict]:
    """One row per approval step, saying plainly what an unapproved gate stops.

    ``blocks`` is the list of steps that name this one in ``depends_on``. Several gates hold
    nothing back in the DAG — the thesis, originality and journal-selection gates are checkpoints
    on the research record rather than prerequisites for a computation — so ``blocks_note`` states
    that instead of letting an empty list read as "this gate is optional".
    """
    all_steps = list(steps or build_workflow())
    rows = []
    for step in all_steps:
        if not step.approval_gate:
            continue
        blocks = [s.code for s in all_steps if step.code in s.depends_on]
        rows.append({"code": step.code, "gate": step.approval_gate.value,
                     "name": step.name, "stage": step.stage.value, "blocks": blocks,
                     "blocks_note": (
                         f"unapproved, these steps never start: {', '.join(blocks)}" if blocks else
                         "no step depends on this gate, so an unapproved decision does not stall "
                         "the run; the record stays PENDING and is reported as pending until a "
                         "named human decides it, and the act the gate covers is never performed "
                         "by the platform in the meantime")})
    return rows


def recorded_states(session, project_id: int) -> dict[str, dict]:
    """What the workflow actually did, step by step: task row merged over handler mirror.

    The status lives on ``research_tasks`` because that is what the orchestrator transitions
    and what a resume reads. The project's pipeline mirror holds each step's summary, which the
    task row does not. Reading only the mirror used to report every completed step as having no
    status, because the mirror is written by the handler before the step succeeds.
    """
    from legalresearch.db import models
    from sqlalchemy import select

    project = session.get(models.ResearchProject, project_id)
    mirror = (((project.settings_overrides or {}).get("pipeline") or {}).get("steps")
              if project is not None else {}) or {}
    rows = session.scalars(
        select(models.ResearchTask).where(models.ResearchTask.project_id == project_id)
    ).all()
    out: dict[str, dict] = {}
    for task in rows:
        base = dict(mirror.get(task.code) or {})
        output = task.output_payload or {}
        base.update({
            "code": task.code,
            "status": str(getattr(task.status, "value", task.status) or ""),
            "name": task.name or base.get("name", ""),
            "stage": str(getattr(task.stage, "value", task.stage) or base.get("stage", "")),
            "kind": str(getattr(task.kind, "value", task.kind) or base.get("kind", "")),
            "headline": str(output.get("headline") or base.get("headline") or ""),
            "error": (task.last_error or "")[:400],
            "attempts": task.attempts or 0,
            "at": (task.finished_at or task.started_at).isoformat() if (
                (task.finished_at or task.started_at)) else base.get("at", ""),
        })
        out[task.code] = base
    for code, payload in mirror.items():
        out.setdefault(code, dict(payload))
    return out
