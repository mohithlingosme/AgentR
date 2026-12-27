"""Loading, validating and compiling ``config/tasks.json`` without inventing anything.

The manifest is a *declaration*, not a program: it states what may run, in what order, with which
capabilities, and where a person must say yes. Turning it into work therefore has two separate
failure modes, and this module distinguishes them deliberately.

**Shape** is checked by pydantic with ``extra="forbid"``, the same rule every request body in this API
uses: an unrecognised key is a mistake in the document, not an option the loader should guess at.

**Meaning** is checked afterwards, one rejection code per distinct mistake, so the message says which
field of which task is wrong and what the platform expected. Every code is in :data:`REJECTION_CODES`
and every code is exercised by a test. Nothing here falls back: an unknown tool, handler, state or
event rejects the manifest instead of resolving to the nearest thing that exists, because a silently
approximated capability is exactly how a document starts describing a system it does not describe.

The compiler's output is ``Step`` objects for the existing engine, with ``stage``, ``kind``,
``handler``, ``agent`` and ``cost_class`` **inherited from the real workflow step** each task type is
compiled onto (``orchestration/workflow.py``), not restated here. That is what keeps a manifest from
becoming a second source of truth about what the pipeline does -- and the coverage rows say plainly
which parts of a declared output contract the inherited step does not produce.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from legalresearch.domain.enums import ApprovalGate, CostClass, StageId, TaskKind
from legalresearch.domain.task_events import (
    AUDIT_FIELDS, STATE_EVENTS, TASK_EVENTS, UNWRITTEN_REASON, WRITTEN_EVENTS,
)
from legalresearch.domain.task_states import MANIFEST_STATES
from legalresearch.orchestration.engine import HANDLERS, Step
from legalresearch.orchestration.manifest_authority import (
    ROLE_RESOLUTIONS, TOOL_CAPABILITIES, TOOL_OUTCOMES, non_negotiable, resolve_role, resolve_tools,
)
from legalresearch.orchestration.workflow import workflow_overview

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_MANIFEST_PATH = REPO_ROOT / "config" / "tasks.json"

#: The document this loader accepts, verbatim from the manifest.
MANIFEST_SCHEMA_ID = "lexresearch.task-manifest/v1"
MANIFEST_TYPE = "lexresearch.task_manifest"
#: Accepted as ``1.x``; a 2.x is refused rather than half-read.
SUPPORTED_SCHEMA_MAJOR = 1

TASK_ID_RE = re.compile(r"^TASK-\d{3}$")
SNAKE_RE = re.compile(r"^[a-z][a-z0-9_]*$")
PLACEHOLDER_RE = re.compile(r"\$\{[A-Z][A-Z0-9_]*\}")

#: The eight task types the manifest declares. A ninth name in a document is a request for a
#: capability no step implements, so it rejects rather than mapping to the closest neighbour.
TASK_TYPES: tuple[str, ...] = (
    "research_planning", "source_retrieval", "legal_research", "evidence_synthesis",
    "gap_analysis", "manuscript_planning", "manuscript_drafting", "publication_preparation",
)
DEPENDENCY_CONDITIONS: tuple[str, ...] = ("validated", "human_approved")
INPUT_TYPES: tuple[str, ...] = ("artifact_ref", "project_field")
GATE_BEHAVIORS: tuple[str, ...] = ("continue", "continue_with_flags", "pause_until_approved")
PRIORITIES: tuple[str, ...] = ("low", "normal", "high", "critical")
INITIAL_STATUSES: tuple[str, ...] = ("pending",)
IDEMPOTENCY_MODES: tuple[str, ...] = ("required", "per_instance")
PROJECT_ISOLATION: tuple[str, ...] = ("strict",)

#: The event vocabulary now lives in ``domain/task_events.py``, which is what lets the writer
#: (``services/task_events.py``) and the reader (this validator) be held to one list. These names are
#: kept as the module the manifest is checked against.
DECLARED_EVENTS: tuple[str, ...] = TASK_EVENTS

#: The 11 audit fields ``run_events`` now carries as columns. Validated as an exact set, so a manifest
#: that renames or drops one is a document the code has not been changed for.
REQUIRED_AUDIT_FIELDS: tuple[str, ...] = AUDIT_FIELDS

#: Where each of the eleven runtime fields the manifest forbids editing *in the document* is actually
#: stored. The names are the manifest's, the columns are this schema's, and the mapping is what makes
#: ``storage: database`` a checkable statement instead of an agreement to disagree later. ``phase`` is
#: set on the fields this build does not persist yet, so the table cannot be read as a claim that
#: all eleven are in place; ``tests/test_manifest_schema.py`` holds every other row against the model.
RUNTIME_FIELD_DESTINATIONS: dict[str, dict[str, str]] = {
    "current_status": {"attribute": "ResearchTask.status",
                       "note": "plus RunQueue.state for the lease, and ResearchTask.manifest_state, "
                               "which services/tasks.py writes on every scheduler transition; "
                               "domain/task_states.project() reads the three back as one state"},
    "attempt_count": {"attribute": "ResearchTask.attempts",
                      "note": "RunQueue.attempt carries the worker-visible count"},
    "worker_id": {"attribute": "RunQueue.owner",
                  "note": "RunQueue.fencing_token is what makes a stale holder's write fail"},
    "lease_expires_at": {"attribute": "RunQueue.lease_until",
                         "note": "RunQueue.heartbeat_at and fencing_token carry the rest of the lease"},
    "started_at": {"attribute": "ResearchTask.started_at",
                   "note": "run_queue has no start column; RunQueue.created_at is the enqueue time"},
    "completed_at": {"attribute": "ResearchTask.finished_at",
                     "note": "the queue's own end is RunQueue.updated_at plus its state"},
    "error_details": {"attribute": "ResearchTask.last_error",
                      "note": "ResearchTask.error_log keeps the earlier attempts"},
    "execution_events": {"attribute": "RunEvent.id",
                         "note": "one row per event, hung off the lease through run_queue_id; "
                                 "the id is the replay cursor, and the eleven audit fields are "
                                 "columns on the same row (domain/task_events.AUDIT_FIELD_COLUMNS)"},
    "result_artifact_id": {"attribute": "ExportArtifact.id",
                           "note": "one provenance row per artifact body or package file, addressed by "
                                   "(task_id, artifact_type, sha256); the JSON body itself is the "
                                   "versioned checkpoint row its provenance row points at"},
    "actual_token_usage": {"attribute": "LlmCall.input_tokens",
                           "note": "with LlmCall.output_tokens, one row per call, and "
                                   "llm_calls.task_instance_id naming the declared task that made it; "
                                   "the per-task totals are ResearchTask.actual_input_tokens and "
                                   "actual_output_tokens, which cost/task_budget keeps and enforces"},
    "actual_cost": {"attribute": "ResearchTask.actual_cost_inr",
                    "note": "estimated_cost_inr is the plan beside it; LlmCall.cost_inr and "
                            "ApiCall.cost_inr give the per-request breakdown"},
}

#: The manifest's five approval types against the platform's ``ApprovalGate`` vocabulary. All five are
#: members now, so every one compiles onto a real `Step.gate`. ``declared=False`` remains the guard
#: for a future type: an approval type with no enforcement site must be *reported* as a gap, not
#: quietly minted as an enum value, because a gate nobody checks only looks like a gate
#: (``SHARE_CONFIDENTIAL`` is today's example of that).
APPROVAL_TYPES: dict[str, dict[str, Any]] = {
    "primary_authority_review": {"gate": "PRIMARY_AUTHORITY_REVIEW", "declared": True},
    "research_gap_and_contribution_approval": {"gate": "RESEARCH_GAP_AND_CONTRIBUTION",
                                               "declared": True},
    "thesis_and_outline_approval": {"gate": "FINAL_THESIS", "declared": True},
    "full_manuscript_review": {"gate": "FINAL_MANUSCRIPT", "declared": True},
    "final_venue_and_submission_package_approval": {"gate": "JOURNAL_SELECTION", "declared": True},
}

#: Task type -> the existing workflow step it compiles onto. ``Step`` fields are inherited from that
#: step, so the manifest never claims a stage or cost class the engine does not already record.
#: ``partial`` names, in the compiler's own words, what the inherited step does not produce; those
#: rows surface in the gap list instead of being quietly treated as satisfied.
BASE_STEP_BY_TASK_TYPE: dict[str, str] = {
    "research_planning": "S06-search-plan",
    "source_retrieval": "S07-discovery",
    "legal_research": "S13-legal-discovery",
    "evidence_synthesis": "S26-synthesis",
    "gap_analysis": "S05-originality",
    "manuscript_planning": "S03-problem",
    "manuscript_drafting": "S28-draft",
    "publication_preparation": "S36-package",
}

#: What one task type's inherited step does not produce, stated field by field.
#:
#: ``note`` is the compiler's own description of where the declared fields come from. ``fields`` is the
#: shorter, harder list: the declared fields this build **cannot** point at in any stored row, with the
#: reason. Those names are what ``orchestration.contract.validate_contract`` is told about, so a
#: published shortfall is reported as a shortfall instead of stopping the graph -- and a field listed
#: here that later *does* get a source is a lie the artifact report will contradict. Treat this as a
#: ratchet: entries leave it when the platform grows the place to store the value, never because a run
#: was blocked. A field missing for any reason not written down here blocks its dependents.
PARTIAL_COVERAGE: dict[str, dict[str, Any]] = {
    "research_planning": {
        "note": ("S06-search-plan writes query strings and provider coverage from the stored protocol; "
                 "jurisdictions and the screening criteria are read from the protocol's own fields, "
                 "which is inheritance rather than authorship by this step"),
        "fields": {
            "concepts": ("no concept list is stored anywhere: discovery.build_queries derives query "
                         "strings from the project title, keywords and ResearchQuestion rows "
                         "(services/discovery.py), it never records the concepts themselves"),
        },
    },
    "source_retrieval": {
        "note": ("S07-discovery records each provider query and its counts; the source records, "
                 "normalised identifiers and coverage report are read back from search_query_logs, "
                 "research_sources and academic_papers at contract validation, not emitted by the step"),
        "fields": {
            "duplicate_decisions": ("deduplication stores a ``dedupe_key`` per source and a "
                                    "``duplicate_records`` count per query, but no row recording the "
                                    "decision taken on any specific pair, so the decision list cannot "
                                    "be reproduced from what is kept"),
        },
    },
    "legal_research": {
        "note": ("S13-legal-discovery creates authority records; every declared field has a column -- "
                 "jurisdiction, official_url/gazette_ref, statutory_provisions.locator, "
                 "legal_snapshots.commencement_date and legal_status -- and the dates are only as good "
                 "as the as-of snapshot behind them"),
        "fields": {},
    },
    "evidence_synthesis": {
        "note": ("S26-synthesis writes the synthesis and its themes; the matrix, claim records and "
                 "evidence links come from academic_papers, extracted_claims and claim_evidence rows "
                 "that S22-S25 produced"),
        "fields": {},
    },
    "gap_analysis": {
        "note": ("S05-originality produces overlaps, underexamined areas and limitations; the gap rows "
                 "themselves are read from research_gaps and the originality report"),
        "fields": {
            "significance": ("significance is the reviewer's judgement, recorded on the approval "
                             "decision at the gate -- the manifest's own acceptance criteria say so -- "
                             "and no handler output asserts it"),
            "feasibility": ("feasibility is likewise the researcher's decision about whether to pursue "
                            "a gap; nothing in this build evaluates it"),
        },
    },
    "manuscript_planning": {
        "note": ("S03-problem fixes the questions, thesis and plan; the section outline is stored on "
                 "the manuscript version at drafting time, so at planning it is read from whichever "
                 "version exists"),
        "fields": {
            "claim_requirements": ("no model or handler holds a claim-requirements list: the platform "
                                   "records claims (extracted_claims) and what they need "
                                   "(needs_pinpoint, expected_source_kind), not the requirement the "
                                   "manifest asks to be written down before drafting"),
        },
    },
    "manuscript_drafting": {
        "note": ("S28-draft assembles sections and citation markers; the claim-to-evidence map, "
                 "citation report and unsupported-claim list are read from S29/S24/S25 rows rather "
                 "than restated by the drafting step"),
        "fields": {},
    },
    "publication_preparation": {
        "note": ("S36-package assembles files locally; the shortlist, legitimacy evidence and "
                 "guideline snapshots it reports were produced by S33/S34/S35 and are read back from "
                 "venue_assessments, journal_requirements and readiness_assessments"),
        "fields": {},
    },
}


def not_emitted_fields(task_type: str) -> dict[str, str]:
    """The declared fields this build publishes as unavailable for ``task_type``, name -> reason."""
    entry = PARTIAL_COVERAGE.get(task_type) or {}
    raw = entry.get("fields") if isinstance(entry, dict) else None
    return {str(k): str(v) for k, v in (raw or {}).items()} if isinstance(raw, dict) else {}


REJECTION_CODES: tuple[str, ...] = (
    "manifest_not_found", "manifest_unreadable", "manifest_not_json", "manifest_schema",
    "manifest_unsupported_version", "manifest_type_mismatch", "manifest_duplicate_task",
    "manifest_workflow_mismatch", "manifest_unknown_task_type", "manifest_unregistered_handler",
    "manifest_base_step_missing", "manifest_undeclared_tool", "manifest_unknown_dependency",
    "manifest_unknown_dependency_condition", "manifest_contract_mismatch",
    "manifest_dependency_cycle",
    "manifest_graph_unreachable", "manifest_unsafe_permission", "manifest_unknown_state",
    "manifest_unknown_event", "manifest_unknown_audit_field", "manifest_unknown_input_type",
    "manifest_unknown_gate", "manifest_unknown_gate_behavior", "manifest_placeholder_expected",
    "manifest_unmapped_runtime_field",
    "manifest_idempotency_missing", "manifest_isolation_not_strict", "manifest_no_handler_agent",
)


class ManifestRejected(ValueError):
    """The document is not one this build can honour. Always carries a code from REJECTION_CODES."""

    kind = "validation"

    def __init__(self, code: str, message: str, **detail: Any):
        if code not in REJECTION_CODES:  # pragma: no cover - guards the vocabulary itself
            raise AssertionError(f"unknown rejection code {code!r}")
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.detail = detail

    def view(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "kind": self.kind, **self.detail}


# --------------------------------------------------------------------------- the document's shape


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Metadata(_Strict):
    name: str
    description: str = ""
    owner: str = ""
    created_at: str | None = None
    updated_at: str | None = None
    environment: str = "development"


class Defaults(_Strict):
    execution_mode: str = "sequential"
    priority: str = "normal"
    max_attempts: int = 3
    timeout_seconds: int = 900
    requires_human_approval: bool = False
    on_failure: str = "retry_then_escalate"
    idempotency: str = "required"
    project_isolation: str = "strict"
    persist_intermediate_artifacts: bool = True


class Policies(_Strict):
    dependency_policy: str = ""
    parallelism_policy: str = ""
    agent_authority: str = ""
    evidence_policy: str = ""
    human_authority: str = ""
    untrusted_input_policy: str = ""
    rights_policy: str = ""
    cross_project_policy: str = ""


class Workflow(_Strict):
    workflow_id: str
    name: str = ""
    version: str = "1.0.0"
    description: str = ""
    entry_task_ids: list[str]
    terminal_task_ids: list[str]
    task_ids: list[str]
    completion_rule: str = ""
    failure_rule: str = ""


class Dependency(_Strict):
    task_id: str
    required_output: str
    condition: str


class Execution(_Strict):
    mode: str
    agent_role: str = ""
    eligible_agent_roles: list[str] = []
    worker_pool: str = ""
    max_parallel_instances: int = 1
    timeout_seconds: int = 600
    max_attempts: int = 3
    idempotency_key: str = ""


class InputRef(_Strict):
    name: str
    type: str
    required: bool = True
    source: str | None = None
    from_task: str | None = None


class OutputContract(_Strict):
    artifact_type: str
    format: str = "application/json"
    required_fields: list[str]


class HumanGate(_Strict):
    required: bool = False
    approval_type: str | None = None
    gate_behavior: str = "continue"


class FailurePolicy(_Strict):
    on_failure: str
    retryable_errors: list[str] = []
    terminal_errors: list[str] = []


class ResourceBudget(_Strict):
    max_model_calls: int = 0
    max_input_tokens: int = 0
    max_output_tokens: int = 0
    max_external_requests: int = 0
    cost_limit: float | None = None
    currency: str | None = None


#: The counted ceilings a task may declare. Each one defaults to ``0``, which is why the compiled payload
#: also records which of them the document wrote (see ``budget_block``).
BUDGET_COUNTERS: tuple[str, ...] = ("max_model_calls", "max_input_tokens", "max_output_tokens",
                                    "max_external_requests")


def budget_block(resource: ResourceBudget) -> dict[str, Any]:
    """One task's ceilings as a payload block, plus which fields the document actually wrote.

    ``declared`` exists because every counter defaults to ``0``: without the marker, a task that writes
    ``max_external_requests: 0`` to mean "this task fetches nothing" is indistinguishable from one that
    left the field alone, and the stricter reading would then be quietly dropped. ``cost_limit`` needs no
    marker because ``null`` already means unset while a number means a rule.
    """
    return {
        "max_model_calls": resource.max_model_calls,
        "max_input_tokens": resource.max_input_tokens,
        "max_output_tokens": resource.max_output_tokens,
        "max_external_requests": resource.max_external_requests,
        "cost_limit": resource.cost_limit,
        "currency": resource.currency,
        "declared": sorted(name for name in BUDGET_COUNTERS if name in resource.model_fields_set),
    }


class Task(_Strict):
    task_id: str
    workflow_id: str
    project_id: str
    parent_task_id: str | None = None
    task_version: str = "1.0.0"
    name: str
    task_type: str
    category: str = ""
    description: str = ""
    objective: str = ""
    priority: str = "normal"
    initial_status: str = "pending"
    dependencies: list[Dependency] = []
    execution: Execution
    inputs: list[InputRef] = []
    permitted_tools: list[str] = []
    prohibited_actions: list[str] = []
    output_contract: OutputContract
    acceptance_criteria: list[str] = []
    quality_checks: list[str] = []
    human_gate: HumanGate = HumanGate()
    failure_policy: FailurePolicy
    resource_budget: ResourceBudget = ResourceBudget()
    tags: list[str] = []


class RuntimeStateContract(_Strict):
    storage: str = "database"
    note: str = ""
    allowed_runtime_states: list[str]
    runtime_fields_not_to_edit_in_manifest: list[str] = []


class Observability(_Strict):
    emit_events: list[str]
    required_audit_fields: list[str]


class Manifest(_Strict):
    schema_version: str
    manifest_version: str
    manifest_type: str
    metadata: Metadata
    defaults: Defaults
    policies: Policies
    workflows: list[Workflow]
    tasks: list[Task]
    runtime_state_contract: RuntimeStateContract
    observability: Observability


# --------------------------------------------------------------------------- loading

def load_manifest(path: str | Path | None = None) -> dict[str, Any]:
    """Read the document, or reject with the reason. Never repairs or fills in what is absent."""
    target = Path(path) if path is not None else DEFAULT_MANIFEST_PATH
    if not target.is_file():
        raise ManifestRejected("manifest_not_found", f"no manifest at {target}")
    try:
        raw = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise ManifestRejected("manifest_unreadable", f"{target}: {exc}") from exc
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ManifestRejected("manifest_not_json", f"{target}: {exc}") from exc
    if not isinstance(document, dict):
        raise ManifestRejected("manifest_schema", "the manifest must be a JSON object")
    return document


def _version_of(schema_version: str) -> tuple[int, int]:
    """``lexresearch.task-manifest/v2`` -> ``(2, 0)``; anything unparsable rejects on shape."""
    match = re.search(r"v(\d+)(?:\.(\d+))?$", str(schema_version or ""))
    if not match:
        raise ManifestRejected("manifest_unsupported_version",
                               f"schema_version {schema_version!r} carries no readable major version")
    return int(match.group(1)), int(match.group(2) or 0)


def registered_handlers() -> dict[str, Any]:
    """The step-handler registry, with ``orchestration.handlers`` imported on demand.

    ``engine.HANDLERS`` is filled by a decorator that runs when ``handlers.py`` is imported, and the
    modules that need the names import it themselves (``workflow.py:325``, ``flow_runner.py:436``,
    ``directed.py:39``). Reading the dict without that import sees an empty registry, which would
    refuse every legitimate manifest as unregistered.
    """
    from legalresearch.orchestration import handlers  # noqa: F401 - registers handlers on import

    return HANDLERS


def validate_manifest(document: dict[str, Any]) -> Manifest:
    """Shape first, then meaning. Raises :class:`ManifestRejected` with a code per mistake."""
    version = str(document.get("schema_version") or "")
    major, minor = _version_of(version)
    if major != SUPPORTED_SCHEMA_MAJOR:
        raise ManifestRejected(
            "manifest_unsupported_version",
            f"schema_version {version!r}: this build reads {MANIFEST_SCHEMA_ID} only "
            f"(major {SUPPORTED_SCHEMA_MAJOR}); a newer major version is refused rather than "
            "partially interpreted",
            declared=version, supported_major=SUPPORTED_SCHEMA_MAJOR, minor=minor)
    declared_type = str(document.get("manifest_type") or "")
    if declared_type != MANIFEST_TYPE:
        raise ManifestRejected("manifest_type_mismatch",
                               f"manifest_type {declared_type!r} is not {MANIFEST_TYPE!r}",
                               declared=declared_type)
    try:
        manifest = Manifest.model_validate(document)
    except ValidationError as exc:
        raise ManifestRejected(
            "manifest_schema", "the manifest does not match the declared schema",
            errors=[{"where": ".".join(str(p) for p in e["loc"]), "problem": e["msg"],
                     "type": e["type"]} for e in exc.errors()][:40]) from exc
    _check_semantics(manifest)
    return manifest


def _check_semantics(manifest: Manifest) -> None:
    ids = [t.task_id for t in manifest.tasks]
    if len(ids) != len(set(ids)):
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        raise ManifestRejected("manifest_duplicate_task",
                               f"task_id repeated: {', '.join(dupes)}", task_ids=dupes)
    known = set(ids)
    for task in manifest.tasks:
        if not TASK_ID_RE.match(task.task_id):
            raise ManifestRejected("manifest_schema",
                                   f"task_id {task.task_id!r} is not TASK-NNN", task_id=task.task_id)
        if PLACEHOLDER_RE.fullmatch(str(task.project_id or "")) is None:
            raise ManifestRejected(
                "manifest_placeholder_expected",
                f"{task.task_id}.project_id must stay the ${{PROJECT_ID}} placeholder: a manifest "
                "that pins a project id would let one document address rows it was never authorised "
                "for", task_id=task.task_id)

    for wf in manifest.workflows:
        declared, listed = set(wf.task_ids), known
        if declared != listed:
            raise ManifestRejected(
                "manifest_workflow_mismatch",
                f"{wf.workflow_id}.task_ids does not match the tasks present",
                missing_from_document=sorted(declared - listed),
                undeclared_tasks=sorted(listed - declared))
        for end, label in ((wf.entry_task_ids, "entry_task_ids"), (wf.terminal_task_ids,
                                                                   "terminal_task_ids")):
            if not end:
                raise ManifestRejected("manifest_workflow_mismatch",
                                       f"{wf.workflow_id}.{label} is empty", workflow=wf.workflow_id)
            if unknown := sorted(set(end) - listed):
                raise ManifestRejected("manifest_workflow_mismatch",
                                       f"{wf.workflow_id}.{label} names tasks outside task_ids: "
                                       f"{', '.join(unknown)}", task_ids=unknown)

    defaults = manifest.defaults
    if defaults.project_isolation not in PROJECT_ISOLATION:
        raise ManifestRejected(
            "manifest_isolation_not_strict",
            f"defaults.project_isolation {defaults.project_isolation!r}: this build only supports "
            "'strict'. A looser value would ask the platform to weaken an isolation control, which a "
            "document cannot do", declared=defaults.project_isolation)
    if defaults.idempotency not in IDEMPOTENCY_MODES:
        raise ManifestRejected("manifest_schema",
                               f"defaults.idempotency {defaults.idempotency!r} is not one of "
                               f"{', '.join(IDEMPOTENCY_MODES)}")

    contract = manifest.runtime_state_contract
    states = list(contract.allowed_runtime_states)
    if unknown_states := sorted(set(states) - set(MANIFEST_STATES)):
        raise ManifestRejected("manifest_unknown_state",
                               "allowed_runtime_states names states with no mapping in "
                               "domain/task_states.py: " + ", ".join(unknown_states),
                               states=unknown_states)
    if not_listed := sorted(set(MANIFEST_STATES) - set(states)):
        raise ManifestRejected(
            "manifest_unknown_state",
            "domain/task_states.py knows states the document does not allow: "
            + ", ".join(not_listed)
            + " -- a state the platform can reach but the manifest never declared would be an "
              "outcome nobody specified", states=not_listed)
    fields = list(contract.runtime_fields_not_to_edit_in_manifest)
    unmapped = sorted(set(fields) - set(RUNTIME_FIELD_DESTINATIONS))
    if unmapped:
        raise ManifestRejected(
            "manifest_unmapped_runtime_field",
            "the contract forbids editing fields this build has no home for: " + ", ".join(unmapped)
            + " -- refuse rather than persist them somewhere the document never named",
            fields=unmapped)
    if extra := sorted(set(RUNTIME_FIELD_DESTINATIONS) - set(fields)):
        raise ManifestRejected(
            "manifest_unmapped_runtime_field",
            "the mapping table carries runtime fields the document does not declare: "
            + ", ".join(extra) + " -- the table is a reading of this contract, not a wish list",
            fields=extra)
    if set(states) != set(MANIFEST_STATES):
        raise ManifestRejected(
            "manifest_unknown_state",
            "the platform projects twelve manifest states; this document declares a different set, "
            "so the projection would be incomplete",
            missing=sorted(set(MANIFEST_STATES) - set(states)),
            extra=sorted(set(states) - set(MANIFEST_STATES)))
    audit = list(manifest.observability.required_audit_fields)
    if unknown_audit := sorted(set(audit) - set(REQUIRED_AUDIT_FIELDS)):
        raise ManifestRejected("manifest_unknown_audit_field",
                               "required_audit_fields names columns that do not exist and are not "
                               "planned: " + ", ".join(unknown_audit), fields=unknown_audit)
    if set(audit) != set(REQUIRED_AUDIT_FIELDS):
        raise ManifestRejected(
            "manifest_unknown_audit_field",
            "the audit record this build writes has exactly eleven fields; a document asking for "
            "fewer or different ones is out of step with the code",
            missing=sorted(set(REQUIRED_AUDIT_FIELDS) - set(audit)),
            extra=sorted(set(audit) - set(REQUIRED_AUDIT_FIELDS)))
    events = list(manifest.observability.emit_events)
    if unknown_events := sorted(set(events) - set(DECLARED_EVENTS)):
        raise ManifestRejected("manifest_unknown_event",
                               "emit_events names events nothing in this build writes: "
                               + ", ".join(unknown_events), events=unknown_events)

    outputs = {t.task_id: t.output_contract.artifact_type for t in manifest.tasks}
    for task in manifest.tasks:
        _check_task(task, known, outputs)


def _check_task(task: Task, known: set[str], outputs: dict[str, str]) -> None:
    tid = task.task_id
    if task.task_type not in TASK_TYPES:
        raise ManifestRejected("manifest_unknown_task_type",
                               f"{tid}.task_type {task.task_type!r} has no base step in this build; "
                               f"declared types: {', '.join(TASK_TYPES)}", task_id=tid)
    if task.initial_status not in INITIAL_STATUSES:
        raise ManifestRejected("manifest_unknown_state",
                               f"{tid}.initial_status {task.initial_status!r}: only "
                               f"{', '.join(INITIAL_STATUSES)} may be declared, because a runtime "
                               "state is what the database records, not the document", task_id=tid)
    if task.priority not in PRIORITIES:
        raise ManifestRejected("manifest_schema",
                               f"{tid}.priority {task.priority!r} is not one of "
                               f"{', '.join(PRIORITIES)}", task_id=tid)
    if not task.execution.idempotency_key.strip():
        raise ManifestRejected("manifest_idempotency_missing",
                               f"{tid}.execution.idempotency_key is empty; creation would not be "
                               "idempotent, which is the guarantee the queue exists to keep",
                               task_id=tid)
    if not task.execution.worker_pool or not SNAKE_RE.match(task.execution.worker_pool):
        raise ManifestRejected("manifest_schema",
                               f"{tid}.execution.worker_pool must be a snake_case pool name",
                               task_id=tid)
    if task.execution.max_parallel_instances < 1:
        raise ManifestRejected("manifest_schema",
                               f"{tid}.execution.max_parallel_instances must be at least 1",
                               task_id=tid)

    for dep in task.dependencies:
        if dep.task_id not in known:
            raise ManifestRejected("manifest_unknown_dependency",
                                   f"{tid} depends on {dep.task_id!r}, which this document does not "
                                   "define", task_id=tid, dependency=dep.task_id)
        if dep.task_id == tid:
            raise ManifestRejected("manifest_dependency_cycle",
                                   f"{tid} depends on itself", path=[tid, tid])
        if dep.condition not in DEPENDENCY_CONDITIONS:
            raise ManifestRejected(
                "manifest_unknown_dependency_condition",
                f"{tid}.dependencies[{dep.task_id}].condition {dep.condition!r}: the platform can "
                f"wait for {', '.join(DEPENDENCY_CONDITIONS)} and nothing else", task_id=tid)
        if dep.required_output and dep.required_output != outputs.get(dep.task_id):
            raise ManifestRejected(
                "manifest_contract_mismatch",
                f"{tid} waits for {dep.required_output!r} from {dep.task_id}, which declares "
                f"{outputs.get(dep.task_id)!r} as its output; the wait could never be satisfied "
                "because nothing in this run writes the name it asks for",
                task_id=tid, dependency=dep.task_id,
                required_output=dep.required_output, declared_output=outputs.get(dep.task_id))

    for ref in task.inputs:
        if ref.type not in INPUT_TYPES:
            raise ManifestRejected("manifest_unknown_input_type",
                                   f"{tid}.inputs[{ref.name}].type {ref.type!r} is not one of "
                                   f"{', '.join(INPUT_TYPES)}", task_id=tid)
        if bool(ref.source) == bool(ref.from_task):
            raise ManifestRejected(
                "manifest_schema",
                f"{tid}.inputs[{ref.name}] must set exactly one of source and from_task: an input "
                "that resolves two ways is a dependency nobody can tell was unsatisfied",
                task_id=tid)
        if ref.from_task and ref.from_task not in known:
            raise ManifestRejected("manifest_unknown_dependency",
                                   f"{tid}.inputs[{ref.name}] reads from {ref.from_task!r}, which this "
                                   "document does not define", task_id=tid)
        if ref.from_task and not any(d.task_id == ref.from_task for d in task.dependencies):
            raise ManifestRejected(
                "manifest_unknown_dependency",
                f"{tid}.inputs[{ref.name}] reads {ref.from_task}'s output while the task declares no "
                "dependency on it, so the read would race the write it depends on", task_id=tid)
        if ref.source and not ref.source.startswith("project."):
            raise ManifestRejected(
                "manifest_schema",
                f"{tid}.inputs[{ref.name}].source {ref.source!r} addresses something outside the "
                "project scope; a read must be project.<field> or name the task that produced it, "
                "because rows are only ever resolved through the project the run belongs to",
                task_id=tid)
        if ref.type == "project_field" and ref.from_task:
            raise ManifestRejected(
                "manifest_schema",
                f"{tid}.inputs[{ref.name}] is a project_field read from {ref.from_task}: a project "
                "field exists before any task runs, so it cannot be an output of one",
                task_id=tid)

    gate = task.human_gate
    if gate.gate_behavior not in GATE_BEHAVIORS:
        raise ManifestRejected("manifest_unknown_gate_behavior",
                               f"{tid}.human_gate.gate_behavior {gate.gate_behavior!r} is not one of "
                               f"{', '.join(GATE_BEHAVIORS)}", task_id=tid)
    if gate.required:
        if not gate.approval_type:
            raise ManifestRejected("manifest_unknown_gate",
                                   f"{tid} requires a human gate but names no approval_type",
                                   task_id=tid)
        if gate.gate_behavior == "continue":
            raise ManifestRejected(
                "manifest_unsafe_permission",
                f"{tid} requires a human gate yet declares gate_behavior 'continue': a required "
                "approval cannot be configured to run past", task_id=tid)
    elif gate.approval_type:
        raise ManifestRejected("manifest_unknown_gate",
                               f"{tid} declares approval_type {gate.approval_type!r} with "
                               "required=false, which would park a gate nobody asked for", task_id=tid)
    if gate.approval_type and gate.approval_type not in APPROVAL_TYPES:
        raise ManifestRejected("manifest_unknown_gate",
                               f"{tid}.human_gate.approval_type {gate.approval_type!r} maps to no "
                               "platform gate; add it to the vocabulary only with an enforcement point",
                               task_id=tid)

    if not task.output_contract.required_fields:
        raise ManifestRejected("manifest_schema",
                               f"{tid}.output_contract.required_fields is empty, so nothing could be "
                               "validated before its dependents unblocked", task_id=tid)
    for name in task.quality_checks:
        if not SNAKE_RE.match(str(name)):
            raise ManifestRejected("manifest_schema",
                                   f"{tid}.quality_checks entry {name!r} is not a snake_case id",
                                   task_id=tid)

    # A request for a capability the platform refuses outright is the document trying to widen its own
    # authority, which is the one thing it cannot do.
    for tool in task.permitted_tools:
        if non_negotiable(tool):
            # Checked before the audit table so the refusal names what was actually wrong with the
            # request: an unrecorded capability and a forbidden one are different mistakes.
            raise ManifestRejected("manifest_unsafe_permission",
                                   f"{tid}.permitted_tools requests {tool!r}, an action this platform "
                                   "does not automate at any privilege level", task_id=tid,
                                   tool=tool)
        if tool not in TOOL_CAPABILITIES:
            raise ManifestRejected("manifest_undeclared_tool",
                                   f"{tid}.permitted_tools requests {tool!r}, which has no audited "
                                   "capability record in this build", task_id=tid)
    for action in task.prohibited_actions:
        if not SNAKE_RE.match(str(action)):
            raise ManifestRejected("manifest_schema",
                                   f"{tid}.prohibited_actions entry {action!r} is not a snake_case id",
                                   task_id=tid)
    for role in [task.execution.agent_role, *task.execution.eligible_agent_roles]:
        if role and role not in ROLE_RESOLUTIONS:
            raise ManifestRejected(
                "manifest_no_handler_agent",
                f"{tid} requests role {role!r}, which has no recorded agent or deterministic step; "
                "roles are resolved against what exists, never granted by request", task_id=tid,
                role=role)

    fp = task.failure_policy
    if overlap := sorted(set(fp.retryable_errors) & set(fp.terminal_errors)):
        raise ManifestRejected("manifest_schema",
                               f"{tid}.failure_policy lists {', '.join(overlap)} as both retryable "
                               "and terminal", task_id=tid)
    if "escalate" not in fp.on_failure and "fail" not in fp.on_failure and "skip" not in fp.on_failure:
        raise ManifestRejected(
            "manifest_schema",
            f"{tid}.failure_policy.on_failure {fp.on_failure!r} states no outcome; every failure must "
            "name what happens next, because a failure that names nothing is how one becomes a "
            "silent success", task_id=tid)

    if task.resource_budget.cost_limit is not None and not task.resource_budget.currency:
        raise ManifestRejected("manifest_schema",
                               f"{tid}.resource_budget.cost_limit needs a currency; a bare number "
                               "cannot be compared against the rupee ceilings the platform enforces",
                               task_id=tid)
    if negative := sorted(name for name in BUDGET_COUNTERS
                          if getattr(task.resource_budget, name) < 0):
        raise ManifestRejected(
            "manifest_schema",
            f"{tid}.resource_budget names {', '.join(negative)} as a negative count; a ceiling below "
            "zero cannot be met by any call, and reading it as 'no rule' would hand the task the "
            "unlimited budget its own document forbade", task_id=tid)

    base = BASE_STEP_BY_TASK_TYPE.get(task.task_type)
    if base is None:  # pragma: no cover - TASK_TYPES and the table are kept in step by a test
        raise ManifestRejected("manifest_base_step_missing",
                               f"{tid}.task_type {task.task_type!r} has no base step mapping",
                               task_id=tid)


# --------------------------------------------------------------------------- the compiled graph


@dataclass
class CompiledTask:
    """One manifest task, resolved: the Step it runs as, and every narrowing applied to it."""

    task: Task
    step: Step
    base_step_code: str
    tools: list[dict[str, Any]] = field(default_factory=list)
    roles: list[dict[str, Any]] = field(default_factory=list)
    gate: dict[str, Any] = field(default_factory=dict)
    gaps: list[dict[str, Any]] = field(default_factory=list)
    not_emitted: dict[str, str] = field(default_factory=dict)

    @property
    def task_id(self) -> str:
        return self.task.task_id

    def view(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "name": self.task.name,
            "task_type": self.task.task_type,
            "priority": self.task.priority,
            "base_step_code": self.base_step_code,
            "step": {"code": self.step.code, "name": self.step.name, "stage": self.step.stage.value,
                     "kind": self.step.kind.value, "handler": self.step.handler,
                     "agent": self.step.agent, "cost_class": self.step.cost_class.value,
                     "depends_on": list(self.step.depends_on),
                     "requires_approval": self.step.requires_approval,
                     "approval_gate": self.step.approval_gate.value if self.step.approval_gate else "",
                     "max_attempts": self.step.max_attempts,
                     "timeout_seconds": self.step.timeout_seconds},
            "dependencies": [{"task_id": d.task_id, "required_output": d.required_output,
                              "condition": d.condition} for d in self.task.dependencies],
            "worker_pool": self.task.execution.worker_pool,
            "max_parallel_instances": self.task.execution.max_parallel_instances,
            "idempotency_key": self.task.execution.idempotency_key,
            "inputs": [{"name": i.name, "type": i.type, "source": i.source or "",
                        "from_task": i.from_task or "", "required": i.required}
                       for i in self.task.inputs],
            "output_contract": {"artifact_type": self.task.output_contract.artifact_type,
                                "format": self.task.output_contract.format,
                                "required_fields": list(self.task.output_contract.required_fields),
                                "declared_not_emitted": sorted(self.not_emitted)},
            "quality_checks": list(self.task.quality_checks),
            "acceptance_criteria": list(self.task.acceptance_criteria),
            "tools": self.tools,
            "roles": self.roles,
            "gate": self.gate,
            "prohibited_actions": sorted(set(self.task.prohibited_actions)),
            "budget": budget_block(self.task.resource_budget),
            "failure_policy": {"on_failure": self.task.failure_policy.on_failure,
                               "retryable_errors": list(self.task.failure_policy.retryable_errors),
                               "terminal_errors": list(self.task.failure_policy.terminal_errors)},
            "gap_count": len(self.gaps),
        }


@dataclass
class ManifestGraph:
    manifest: Manifest
    nodes: dict[str, CompiledTask]
    order: list[str]
    edges: list[tuple[str, str]]
    entry: tuple[str, ...]
    terminal: tuple[str, ...]
    gaps: list[dict[str, Any]]

    def steps(self) -> list[Step]:
        return [self.nodes[tid].step for tid in self.order]

    def view(self) -> dict[str, Any]:
        return {
            "workflow_id": self.manifest.workflows[0].workflow_id if self.manifest.workflows else "",
            "entry": list(self.entry), "terminal": list(self.terminal), "order": list(self.order),
            "edges": [{"from": a, "to": b} for a, b in self.edges],
            "nodes": [self.nodes[t].view() for t in self.order],
            "gaps": list(self.gaps),
        }


def _toposort(nodes: dict[str, CompiledTask], edges: list[tuple[str, str]]) -> list[str]:
    """Kahn's algorithm with a deterministic tie-break, and the cycle path on failure."""
    indegree = {tid: 0 for tid in nodes}
    forward: dict[str, list[str]] = {tid: [] for tid in nodes}
    for src, dst in edges:
        forward[src].append(dst)
        indegree[dst] += 1
    ready = sorted(tid for tid, n in indegree.items() if n == 0)
    order: list[str] = []
    while ready:
        tid = ready.pop(0)
        order.append(tid)
        for nxt in sorted(forward[tid]):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
                ready.sort()
    if len(order) != len(nodes):
        remaining = sorted(set(nodes) - set(order))
        raise ManifestRejected("manifest_dependency_cycle",
                               "the task graph contains a cycle, so it has no execution order",
                               path=_cycle_path(nodes, remaining), tasks=remaining)
    return order


def _cycle_path(nodes: dict[str, CompiledTask], candidates: list[str]) -> list[str]:
    """Walk the sub-graph the sort could not place, until an edge returns to a visited node."""
    allowed = set(candidates)
    deps = {tid: [d.task_id for d in nodes[tid].task.dependencies if d.task_id in allowed]
            for tid in candidates}
    seen: list[str] = []
    cursor = candidates[0]
    while cursor not in seen:
        seen.append(cursor)
        nxt = deps.get(cursor) or []
        if not nxt:
            break
        cursor = nxt[0]
    return [*seen, cursor]


def compile_graph(manifest: Manifest, settings: Any = None) -> ManifestGraph:
    """Manifest -> the graph the engine can run, with every gap the manifest cannot close."""
    base_steps = {row["code"]: row for row in workflow_overview()}
    nodes = {t.task_id: _compile_task(t, base_steps, settings) for t in manifest.tasks}
    edges = sorted({(d.task_id, t.task_id) for t in manifest.tasks
                    for d in t.dependencies if d.task_id in nodes})
    order = _toposort(nodes, edges)
    wf = manifest.workflows[0]
    reachable = _reachable(wf.entry_task_ids, edges)
    if missing := sorted(set(nodes) - reachable):
        raise ManifestRejected("manifest_graph_unreachable",
                               "no path from the declared entry tasks reaches: " + ", ".join(missing),
                               tasks=missing, entry=list(wf.entry_task_ids))
    backwards = _reachable(wf.terminal_task_ids, [(b, a) for a, b in edges])
    if stranded := sorted(set(nodes) - backwards):
        raise ManifestRejected("manifest_graph_unreachable",
                               "nothing connects these tasks to a terminal task: "
                               + ", ".join(stranded), tasks=stranded,
                               terminal=list(wf.terminal_task_ids))
    graph = ManifestGraph(manifest=manifest, nodes=nodes, order=order, edges=edges,
                          entry=tuple(wf.entry_task_ids), terminal=tuple(wf.terminal_task_ids),
                          gaps=_graph_gates_and_states(manifest, nodes)
                                + [g for n in nodes.values() for g in n.gaps])
    return graph


def _reachable(starts: list[str], edges: list[tuple[str, str]]) -> set[str]:
    forward: dict[str, list[str]] = {}
    for src, dst in edges:
        forward.setdefault(src, []).append(dst)
    seen = set(starts)
    stack = list(starts)
    while stack:
        for nxt in forward.get(stack.pop(), ()):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return seen


def _compile_task(task: Task, base_steps: dict[str, Any], settings: Any) -> CompiledTask:
    base = base_steps.get(BASE_STEP_BY_TASK_TYPE[task.task_type])
    if base is None:
        raise ManifestRejected("manifest_base_step_missing",
                               f"{task.task_id} compiles onto {BASE_STEP_BY_TASK_TYPE[task.task_type]!r}, "
                               "which the current workflow does not contain", task_id=task.task_id)
    handler = str(base["handler"])
    if handler not in registered_handlers():
        raise ManifestRejected("manifest_unregistered_handler",
                               f"{task.task_id} compiles onto handler {handler!r}, which no module has "
                               "registered in orchestration.engine.HANDLERS", task_id=task.task_id,
                               handler=handler)
    approval_gate = None
    gate_info: dict[str, Any] = {}
    gaps: list[dict[str, Any]] = []
    if task.human_gate.required and task.human_gate.approval_type:
        gate_info = dict(APPROVAL_TYPES[task.human_gate.approval_type])
        gate_info["approval_type"] = task.human_gate.approval_type
        gate_info["behavior"] = task.human_gate.gate_behavior
        if gate_info["declared"]:
            approval_gate = ApprovalGate[gate_info["gate"]]
        else:
            gaps.append({"kind": "gate", "code": "gate_not_declared", "task_id": task.task_id,
                         "detail": (f"'{task.human_gate.approval_type}' has no ApprovalGate member "
                                    f"yet ({gate_info['gate']} arrives with its enforcement in "
                                    f"{gate_info.get('phase', 'a later phase')}); until then this "
                                    "task cannot park, and the platform will not add an "
                                    "unenforced gate")})
    elif str(base.get("gate") or ""):
        gate_info = {"approval_type": "", "gate": base["gate"], "declared": True,
                     "behavior": "inherited from the base step"}

    agent = str(base["agent"] or "")
    primary = resolve_role(task.execution.agent_role)
    roles = [primary, *[resolve_role(r) for r in task.execution.eligible_agent_roles if r]]
    if task.execution.agent_role and not primary["available"]:
        gaps.append({"kind": "role", "code": "declared_role_unavailable", "task_id": task.task_id,
                     "detail": (f"role '{task.execution.agent_role}' resolves to nothing: "
                                f"{primary['note']}")})
    for fallback in roles[1:]:
        # An eligible role is a promise about what happens when the primary one is busy or refuses.
        # Naming a role with no agent behind it is a fallback that will not be there.
        if not fallback["available"]:
            gaps.append({"kind": "role", "code": "declared_role_unavailable",
                         "task_id": task.task_id,
                         "detail": (f"eligible role '{fallback['role']}' resolves to nothing: "
                                    f"{fallback['note']}")})
    if agent and primary["available"] and primary["kind"] == "agent" \
            and primary["agent"] != agent:
        gaps.append({"kind": "role", "code": "role_agent_mismatch", "task_id": task.task_id,
                     "detail": (f"the manifest asks for {task.execution.agent_role!r} but the step "
                                f"this compiles onto runs {agent!r}; the step's agent wins, because "
                                "authority lives in code")})
    if not agent and primary["kind"] == "agent":
        gaps.append({"kind": "role", "code": "handler_runs_no_agent", "task_id": task.task_id,
                     "detail": (f"{base['code']} is a {base['kind']} step with no agent; the role "
                                f"{task.execution.agent_role!r} is recorded for the audit trail only")})

    for ref in task.inputs:
        if not ref.source:
            continue
        gaps.append({
            "kind": "input", "code": "input_held_outside_manifest", "task_id": task.task_id,
            "detail": (f"{ref.name} reads {ref.source}, which nothing in this document writes"
                       + ("; it is required, so the task cannot start until the value is already on "
                          "the project -- and approving a research question or protocol is an act the "
                          "manifest itself forbids an agent from performing"
                          if ref.required else
                          "; it is optional, so an absent value is a reported gap, not a blocker")
                       )})

    step = Step(
        code=task.task_id, name=task.name[:160], stage=StageId[base["stage"]],
        kind=TaskKind[base["kind"]], handler=handler, agent=agent,
        cost_class=CostClass[base["cost_class"]],
        depends_on=tuple(d.task_id for d in task.dependencies),
        requires_approval=bool(task.human_gate.required), approval_gate=approval_gate,
        max_attempts=max(1, min(int(task.execution.max_attempts), 10)),
        timeout_seconds=max(1, min(int(task.execution.timeout_seconds), 7200)),
        resumable=True,
        payload={
            "manifest_task": True, "task_id": task.task_id, "task_type": task.task_type,
            "category": task.category, "objective": task.objective,
            #: The role the document named, kept beside the agent it resolved to (``step.agent``). The
            #: event stream records both: what ran is the fact, what was asked is the intent.
            "agent_role": task.execution.agent_role,
            "worker_pool": task.execution.worker_pool,
            "max_parallel_instances": int(task.execution.max_parallel_instances),
            "idempotency_key_template": task.execution.idempotency_key,
            "permitted_tools": sorted(task.permitted_tools),
            "prohibited_actions": sorted(set(task.prohibited_actions)),
            "output_contract": {"artifact_type": task.output_contract.artifact_type,
                                "format": task.output_contract.format,
                                "required_fields": list(task.output_contract.required_fields)},
            "quality_checks": list(task.quality_checks),
            "acceptance_criteria": list(task.acceptance_criteria),
            "human_gate": gate_info,
            "resource_budget": budget_block(task.resource_budget),
            "failure_policy": task.failure_policy.model_dump(),
            "inputs": [i.model_dump() for i in task.inputs],
        },
    )
    tools = resolve_tools(task.permitted_tools, settings)
    for row in tools:
        if row["status"] == "unavailable":
            gaps.append({"kind": "tool", "code": "capability_unavailable", "task_id": task.task_id,
                         "detail": (f"{row['tool']}: {row['note']} Refusing this tool is the correct "
                                    "behaviour; a substitute result would be fabricated")})
    coverage = PARTIAL_COVERAGE.get(task.task_type) or {}
    if coverage:
        reasons = not_emitted_fields(task.task_type)
        gaps.append({"kind": "contract", "code": "contract_partially_covered", "task_id": task.task_id,
                     "detail": (f"{base['code']} does not by itself emit every declared field: "
                                f"{coverage.get('note', '')}"),
                     "not_emitted": reasons})
    if "retry" in task.failure_policy.on_failure and task.failure_policy.on_failure != \
            "retry_then_escalate":
        gaps.append({"kind": "policy", "code": "retry_granularity", "task_id": task.task_id,
                     "detail": (f"on_failure {task.failure_policy.on_failure!r} asks for partial "
                                "retries; the engine retries the whole task with bounded backoff, "
                                "keeping completed checkpoints rather than completed sub-words")})
    if task.resource_budget.cost_limit is None:
        gaps.append({"kind": "budget", "code": "cost_limit_unset", "task_id": task.task_id,
                     "detail": ("cost_limit is null, which with LRP_ALLOW_PAID_APIS=false means "
                                "unset, not unlimited: no paid call is authorised by this document")})
    return CompiledTask(task=task, step=step, base_step_code=str(base["code"]), tools=tools,
                        roles=roles, gate=gate_info, gaps=gaps,
                        not_emitted=not_emitted_fields(task.task_type))


def _graph_gates_and_states(manifest: Manifest, nodes: dict[str, CompiledTask]) -> list[dict[str, Any]]:
    """Cross-task observations: gate vocabulary, and states with no event that carries them."""
    out: list[dict[str, Any]] = []
    for approval_type, info in APPROVAL_TYPES.items():
        if info["declared"]:
            continue
        users = sorted(t for t, n in nodes.items() if n.task.human_gate.approval_type == approval_type)
        if users:
            out.append({"kind": "gate", "code": "gate_pending_implementation", "task_id": "*",
                        "task_ids": users,
                        "detail": (f"'{approval_type}' -> ApprovalGate.{info['gate']} is not a member "
                                   f"yet; it arrives with its enforcement point in "
                                   f"{info.get('phase', 'a later phase')}, not as an unenforced "
                                   "enum value")})
    for runtime_field, dest in RUNTIME_FIELD_DESTINATIONS.items():
        if dest.get("phase"):
            out.append({"kind": "state", "code": "runtime_field_pending", "task_id": "*",
                        "detail": (f"the contract's {runtime_field!r} is not a column yet: it reads "
                                   f"from {dest['attribute']} today and gains its declared home in "
                                   f"{dest['phase']}; {dest.get('note', '')}")})
    declared_events = set(manifest.observability.emit_events)
    for state, names in STATE_EVENTS.items():
        if not names:
            out.append({"kind": "event", "code": "state_without_event", "task_id": "*",
                        "detail": (f"manifest state '{state}' has no event in the declared "
                                   "emit_events list; it is persisted and projected, and reported "
                                   "through the policy_decision of the event that caused it")})
        elif not (set(names) & declared_events):
            out.append({"kind": "event", "code": "event_not_declared", "task_id": "*",
                        "detail": f"state '{state}' would emit {', '.join(names)}, none of which the "
                                  "manifest declares"})
    for name in sorted(declared_events - set(WRITTEN_EVENTS)):
        out.append({"kind": "event", "code": "event_not_written", "task_id": "*",
                    "detail": (f"'{name}' is in the platform's vocabulary but has no emission point: "
                               f"{UNWRITTEN_REASON.get(name, 'nothing in this build writes it')}. The "
                               "emitter refuses the name rather than recording a row for work that "
                               "was not done")})
    if len(manifest.workflows) > 1:
        out.append({"kind": "workflow", "code": "single_workflow_compiled", "task_id": "*",
                    "detail": (f"the document declares {len(manifest.workflows)} workflows; the "
                               "compiler runs the first, and the others are reported rather than "
                               "silently ignored")})
    return out


def describe(document: dict[str, Any] | None = None, *, settings: Any = None,
             path: str | Path | None = None) -> dict[str, Any]:
    """The inspectable answer for ``GET /tasks/manifest``: plan, vocabularies, gaps, rejections.

    ``settings`` is keyword-only because it changes what the environment permits, not what the
    document says; passing it in the ``document`` slot would silently validate the settings object.
    """
    try:
        manifest = validate_manifest(document if document is not None else load_manifest(path))
    except ManifestRejected as exc:
        return {"accepted": False, "error": exc.view(), "gaps": [], "tasks": []}
    graph = compile_graph(manifest, settings)
    wf = manifest.workflows[0]
    counts = {"tools_available": 0, "tools_gated": 0, "tools_unavailable": 0}
    seen_tools: dict[str, str] = {}
    for node in graph.nodes.values():
        for row in node.tools:
            # A tool two tasks both request is one capability, not two: the split has to be readable
            # against the names in the capability map, so each tool is counted once.
            if row["status"] in TOOL_OUTCOMES:
                seen_tools.setdefault(row["tool"], row["status"])
    for status in seen_tools.values():
        counts[f"tools_{status}"] += 1
    return {
        "accepted": True,
        "schema_version": manifest.schema_version,
        "manifest_version": manifest.manifest_version,
        "manifest_type": manifest.manifest_type,
        "workflow": {"workflow_id": wf.workflow_id, "name": wf.name, "version": wf.version,
                    "entry_task_ids": list(wf.entry_task_ids),
                    "terminal_task_ids": list(wf.terminal_task_ids),
                    "completion_rule": wf.completion_rule, "failure_rule": wf.failure_rule},
        "defaults": manifest.defaults.model_dump(),
        "policies": manifest.policies.model_dump(),
        "runtime_state_contract": {
            "storage": manifest.runtime_state_contract.storage,
            "allowed_runtime_states": list(manifest.runtime_state_contract.allowed_runtime_states),
            "platform_states": list(MANIFEST_STATES),
            "fields_not_editable_in_manifest":
                list(manifest.runtime_state_contract.runtime_fields_not_to_edit_in_manifest),
            "field_destinations": {k: dict(v) for k, v in RUNTIME_FIELD_DESTINATIONS.items()},
        },
        "observability": {"emit_events": list(manifest.observability.emit_events),
                          "required_audit_fields": list(manifest.observability.required_audit_fields)},
        "task_count": len(graph.order),
        "counts": {"tasks": len(graph.order), "edges": len(graph.edges), "gaps": len(graph.gaps),
                   "gates_required": sum(1 for n in graph.nodes.values()
                                         if n.task.human_gate.required),
                   "distinct_tools": len({r["tool"] for n in graph.nodes.values() for r in n.tools}),
                   **counts},
        "tasks": [graph.nodes[t].view() for t in graph.order],
        "gaps": graph.gaps,
        "rejection_codes": list(REJECTION_CODES),
    }
