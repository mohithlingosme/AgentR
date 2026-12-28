"""The manifest's shape, its version policy, and the registries it is checked against.

Smoke tier, because every later phase reads this document and none of them should be able to read a
half-accepted one. The rule the whole module tests is the directive's own: *invalid fields are never
silently ignored, and a requested capability is never treated as an existing one.* So two things are
held here -- that a mutated document rejects with a named code, and that the code the manifest uses
(tools, roles, handlers, runtime columns) still points at something real.

The second half is the part that rots. ``config/tasks.json`` names 33 tools and 19 roles; this repo
has 12 agents and 21 adapters, and neither list widens because a document asked. These tests fail if
the audit table in ``orchestration/manifest_authority.py`` claims a file that no longer exists, an
agent that was never registered, or a provider outside the declared ``ProviderId`` vocabulary -- the
same standard ``tests/test_truthful_claims.py`` holds the provider screen to.
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest

from legalresearch.config import get_settings
from legalresearch.domain.enums import ProviderId, TaskStatus
from legalresearch.orchestration import manifest as mf
from legalresearch.orchestration.manifest import (
    MANIFEST_SCHEMA_ID,
    MANIFEST_TYPE,
    REJECTION_CODES,
    ManifestRejected,
    load_manifest,
    validate_manifest,
)
from legalresearch.orchestration.manifest_authority import (
    ROLE_RESOLUTIONS,
    TOOL_CAPABILITIES,
    registered_agents,
    resolve_role,
    resolve_tools,
    undeclared_providers,
)

SRC_ROOT = Path(mf.__file__).resolve().parents[1]
DOC_PATH = Path(__file__).resolve().parents[1] / "docs" / "MANIFEST_ORCHESTRATION.md"


@pytest.fixture
def doc() -> dict[str, Any]:
    """A private copy of the committed document, so a mutation cannot leak into another test."""
    return copy.deepcopy(load_manifest())


def task(document: dict[str, Any], task_id: str) -> dict[str, Any]:
    return next(t for t in document["tasks"] if t["task_id"] == task_id)


def assert_rejected(document: dict[str, Any], code: str) -> str:
    with pytest.raises(ManifestRejected) as raised:
        validate_manifest(document)
    assert raised.value.code == code, raised.value.message
    assert raised.value.kind == "validation"
    assert code in REJECTION_CODES
    return raised.value.message


# ----------------------------------------------------------------------- the committed document


def test_the_document_on_disk_is_the_one_this_build_reads(doc):
    assert doc["schema_version"] == MANIFEST_SCHEMA_ID == "lexresearch.task-manifest/v1"
    assert doc["manifest_type"] == MANIFEST_TYPE
    assert mf.DEFAULT_MANIFEST_PATH.name == "tasks.json"
    assert json.loads(mf.DEFAULT_MANIFEST_PATH.read_text(encoding="utf-8")) == doc


def test_the_committed_document_validates_and_is_not_relaxed(doc):
    manifest = validate_manifest(doc)
    assert [t.task_id for t in manifest.tasks] == [f"TASK-{n:03d}" for n in range(1, 9)]
    # Nothing was invented to get here: the eight tasks are the document's own, in its own order.
    assert manifest.workflows[0].task_ids == [t.task_id for t in manifest.tasks]
    assert manifest.defaults.project_isolation == "strict"
    assert manifest.defaults.idempotency == "required"


def test_the_loader_reports_what_it_could_not_read(tmp_path):
    with pytest.raises(ManifestRejected) as missing:
        load_manifest(tmp_path / "absent.json")
    assert missing.value.code == "manifest_not_found"

    not_json = tmp_path / "notjson.json"
    not_json.write_text("{this is not json", encoding="utf-8")
    with pytest.raises(ManifestRejected) as bad:
        load_manifest(not_json)
    assert bad.value.code == "manifest_not_json"

    scalar = tmp_path / "scalar.json"
    scalar.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ManifestRejected) as shape:
        load_manifest(scalar)
    assert shape.value.code == "manifest_schema"


def test_a_file_that_cannot_be_opened_is_a_refusal_not_a_traceback(tmp_path, monkeypatch):
    """The OSError branch of the loader: unreadable is an answer, not a crash the caller decodes."""
    locked = tmp_path / "locked.json"
    locked.write_text('{"schema_version": "lexresearch.task-manifest/v1"}', encoding="utf-8")

    def _deny(self, *args, **kwargs):
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, "read_text", _deny)
    try:
        with pytest.raises(ManifestRejected) as refused:
            load_manifest(locked)
    finally:
        monkeypatch.undo()
    assert refused.value.code == "manifest_unreadable"
    assert refused.value.kind == "validation"
    assert str(locked) in refused.value.message, "the refusal has to name the file it could not open"


def test_every_rejection_code_is_exercised_by_a_test():
    """A code nothing raises against is a code that can rot, exactly like a branch nothing calls.

    ``test_every_declared_rejection_code_is_somewhere_reachable`` proves each one can fire. This proves
    each one is actually fired at, somewhere in the manifest suite, so a later phase cannot delete the
    branch and keep a green build.
    """
    suite = sorted(Path(__file__).resolve().parent.glob("test_manifest_*.py")) + \
        sorted(Path(__file__).resolve().parent.glob("test_task_*.py"))
    assert len(suite) >= 4, suite
    text = "\n".join(f.read_text(encoding="utf-8") for f in suite)
    unexercised = [code for code in REJECTION_CODES if f'"{code}"' not in text]
    assert not unexercised, f"no manifest test asks for these refusals: {unexercised}"


# ----------------------------------------------------------------------- version policy


@pytest.mark.parametrize("version", ["lexresearch.task-manifest/v2", "lexresearch.task-manifest/v2.0",
                                     "lexresearch.task-manifest/v10"])
def test_a_newer_major_version_is_refused_rather_than_partially_read(doc, version):
    doc["schema_version"] = version
    message = assert_rejected(doc, "manifest_unsupported_version")
    assert "refused" in message or "reads" in message


def test_an_older_major_version_is_refused_too(doc):
    """Nothing here claims that a v0 document means the same thing as a v1 one."""
    doc["schema_version"] = "lexresearch.task-manifest/v0.9"
    assert_rejected(doc, "manifest_unsupported_version")


@pytest.mark.parametrize("version", ["lexresearch.task-manifest/v1", "lexresearch.task-manifest/v1.4"])
def test_minor_versions_inside_the_supported_major_are_read(doc, version):
    doc["schema_version"] = version
    assert validate_manifest(doc).schema_version == version


def test_a_version_with_no_readable_number_rejects_on_shape(doc):
    doc["schema_version"] = "lexresearch.task-manifest/latest"
    assert_rejected(doc, "manifest_unsupported_version")


def test_a_differently_typed_document_is_not_accepted(doc):
    doc["manifest_type"] = "lexresearch.workflow"
    assert_rejected(doc, "manifest_type_mismatch")


# ----------------------------------------------------------------------- strictness of the shape


def test_unknown_top_level_keys_reject_rather_than_get_ignored(doc):
    doc["tasks_that_do_not_exist"] = []
    assert_rejected(doc, "manifest_schema")


def test_unknown_fields_inside_a_task_reject(doc):
    task(doc, "TASK-001")["run_on_my_machine_instead"] = True
    assert_rejected(doc, "manifest_schema")


@pytest.mark.parametrize("dropped", ["tasks", "workflows", "runtime_state_contract", "observability",
                                     "manifest_version"])
def test_a_missing_required_section_rejects_rather_than_defaulting(doc, dropped):
    doc.pop(dropped)
    assert_rejected(doc, "manifest_schema")


def test_a_task_missing_its_output_contract_rejects(doc):
    task(doc, "TASK-003").pop("output_contract")
    assert_rejected(doc, "manifest_schema")


def test_an_empty_output_contract_would_validate_nothing(doc):
    task(doc, "TASK-004")["output_contract"]["required_fields"] = []
    message = assert_rejected(doc, "manifest_schema")
    assert "dependents" in message


# ----------------------------------------------------------------------- every rejection code is real


REJECTIONS: list[tuple[str, str, Any]] = [
    ("manifest_duplicate_task", "TASK-001",
     lambda d: d["tasks"].append(copy.deepcopy(task(d, "TASK-001")))),
    ("manifest_schema", "TASK-001", lambda d: task(d, "TASK-001").update(task_id="JOB-001")),
    ("manifest_placeholder_expected", "TASK-002",
     lambda d: task(d, "TASK-002").update(project_id="0f0f0f0f-real-project")),
    ("manifest_workflow_mismatch", "TASK-005", lambda d: d["workflows"][0]["task_ids"].remove("TASK-005")),
    ("manifest_workflow_mismatch", "TASK-008",
     lambda d: d["workflows"][0]["terminal_task_ids"].append("TASK-999")),
    ("manifest_isolation_not_strict", "defaults",
     lambda d: d["defaults"].update(project_isolation="best_effort")),
    ("manifest_schema", "defaults", lambda d: d["defaults"].update(idempotency="whatever")),
    ("manifest_unknown_task_type", "TASK-003", lambda d: task(d, "TASK-003").update(task_type="vibes")),
    ("manifest_unknown_state", "TASK-003", lambda d: task(d, "TASK-003").update(initial_status="ready")),
    ("manifest_schema", "TASK-003", lambda d: task(d, "TASK-003").update(priority="urgent")),
    ("manifest_idempotency_missing", "TASK-004",
     lambda d: task(d, "TASK-004")["execution"].update(idempotency_key="   ")),
    ("manifest_schema", "TASK-004",
     lambda d: task(d, "TASK-004")["execution"].update(worker_pool="Legal Research")),
    ("manifest_schema", "TASK-004",
     lambda d: task(d, "TASK-004")["execution"].update(max_parallel_instances=0)),
    ("manifest_unknown_dependency", "TASK-006",
     lambda d: task(d, "TASK-006")["dependencies"].append(
         {"task_id": "TASK-404", "required_output": "nothing", "condition": "validated"})),
    ("manifest_dependency_cycle", "TASK-006",
     lambda d: task(d, "TASK-006")["dependencies"].append(
         {"task_id": "TASK-006", "required_output": "manuscript_plan", "condition": "validated"})),
    ("manifest_unknown_dependency_condition", "TASK-002",
     lambda d: task(d, "TASK-002")["dependencies"][0].update(condition="eventually")),
    ("manifest_contract_mismatch", "TASK-002",
     lambda d: task(d, "TASK-002")["dependencies"][0].update(required_output="something_else")),
    ("manifest_unknown_input_type", "TASK-001",
     lambda d: task(d, "TASK-001")["inputs"][0].update(type="database_query")),
    ("manifest_schema", "TASK-001",
     lambda d: task(d, "TASK-001")["inputs"][0].update(
         source="project.approved_protocol", from_task="TASK-009")),
    ("manifest_unknown_dependency", "TASK-004",
     lambda d: task(d, "TASK-004")["inputs"].append(
         {"name": "ghost", "type": "artifact_ref", "from_task": "TASK-777"})),
    ("manifest_unknown_dependency", "TASK-004",
     lambda d: task(d, "TASK-004")["inputs"].append(
         {"name": "unwaited", "type": "artifact_ref", "from_task": "TASK-001"})),
    ("manifest_schema", "TASK-001",
     lambda d: task(d, "TASK-001")["inputs"][0].update(source="global.something")),
    ("manifest_schema", "TASK-003",
     lambda d: task(d, "TASK-003")["inputs"].append(
         {"name": "weird", "type": "project_field", "from_task": "TASK-001", "source": None})),
    ("manifest_unknown_gate", "TASK-001",
     lambda d: task(d, "TASK-001").update(
         human_gate={"required": False, "approval_type": "thesis_and_outline_approval",
                     "gate_behavior": "continue"})),
    ("manifest_unknown_gate", "TASK-003",
     lambda d: task(d, "TASK-003").update(
         human_gate={"required": True, "approval_type": None,
                     "gate_behavior": "pause_until_approved"})),
    ("manifest_unknown_gate", "TASK-003",
     lambda d: task(d, "TASK-003").update(
         human_gate={"required": True, "approval_type": "hall_pass",
                     "gate_behavior": "pause_until_approved"})),
    ("manifest_unknown_gate_behavior", "TASK-005",
     lambda d: task(d, "TASK-005")["human_gate"].update(gate_behavior="run_anyway")),
    ("manifest_unsafe_permission", "TASK-006",
     lambda d: task(d, "TASK-006")["human_gate"].update(gate_behavior="continue")),
    ("manifest_unsafe_permission", "TASK-008",
     lambda d: task(d, "TASK-008")["permitted_tools"].append("manuscript_submit")),
    ("manifest_undeclared_tool", "TASK-002",
     lambda d: task(d, "TASK-002")["permitted_tools"].append("quantum_peer_review")),
    ("manifest_schema", "TASK-002", lambda d: task(d, "TASK-002")["quality_checks"].append("Not Snake")),
    ("manifest_no_handler_agent", "TASK-005",
     lambda d: task(d, "TASK-005")["execution"].update(agent_role="emotional_support")),
    ("manifest_no_handler_agent", "TASK-005",
     lambda d: task(d, "TASK-005")["execution"].update(eligible_agent_roles=["ghost_role"])),
    ("manifest_schema", "TASK-007",
     lambda d: task(d, "TASK-007")["failure_policy"].update(
         retryable_errors=["timeout"], terminal_errors=["timeout"])),
    ("manifest_schema", "TASK-007",
     lambda d: task(d, "TASK-007")["failure_policy"].update(on_failure="pray")),
    ("manifest_schema", "TASK-008",
     lambda d: task(d, "TASK-008")["resource_budget"].update(cost_limit=500.0, currency=None)),
    ("manifest_unknown_state", "contract",
     lambda d: d["runtime_state_contract"]["allowed_runtime_states"].append("ascended")),
    ("manifest_unknown_state", "contract",
     lambda d: d["runtime_state_contract"]["allowed_runtime_states"].remove("validating")),
    ("manifest_unmapped_runtime_field", "contract",
     lambda d: d["runtime_state_contract"]["runtime_fields_not_to_edit_in_manifest"].append("soul")),
    ("manifest_unmapped_runtime_field", "contract",
     lambda d: d["runtime_state_contract"]["runtime_fields_not_to_edit_in_manifest"].remove("worker_id")),
    ("manifest_unknown_audit_field", "observability",
     lambda d: d["observability"]["required_audit_fields"].append("client_ip")),
    ("manifest_unknown_audit_field", "observability",
     lambda d: d["observability"]["required_audit_fields"].remove("policy_decision")),
    ("manifest_unknown_event", "observability",
     lambda d: d["observability"]["emit_events"].append("task.pwned")),
]


@pytest.mark.parametrize("code,where,mutate", REJECTIONS,
                         ids=[f"{c}[{w}{i}]" for i, (c, w, _) in enumerate(REJECTIONS)])
def test_a_document_this_build_cannot_honour_is_refused_by_name(doc, code, where, mutate):
    """One mistake, one code. A refusal that does not say which is a refusal nobody can act on."""
    mutate(doc)
    assert_rejected(doc, code)


def test_the_rejection_carries_the_task_that_caused_it(doc):
    task(doc, "TASK-004")["permitted_tools"].append("quantum_peer_review")
    with pytest.raises(ManifestRejected) as raised:
        validate_manifest(doc)
    assert raised.value.view() == {"code": raised.value.code, "message": raised.value.message,
                                   "kind": "validation", "task_id": "TASK-004"}


def test_every_declared_rejection_code_is_somewhere_reachable():
    """The API advertises the vocabulary, so the vocabulary may not contain a code nothing raises."""
    source = Path(mf.__file__).read_text(encoding="utf-8")
    outside_the_tuple = re.sub(r'REJECTION_CODES: tuple\[str, \.\.\.\] = \(.*?\)', '', source,
                               flags=re.DOTALL)
    raised = set(re.findall(r'ManifestRejected\(\s*"([a-z_]+)"', outside_the_tuple))
    assert raised == set(REJECTION_CODES), sorted(set(REJECTION_CODES) ^ raised)


def test_an_unknown_rejection_code_is_a_bug_not_a_fallback():
    with pytest.raises(AssertionError):
        ManifestRejected("manifest_we_havent_thought_of", "nope")


# ----------------------------------------------------------------------- the registries behind it


def test_every_requested_tool_has_an_audited_row_and_every_row_is_named_by_the_document(doc):
    requested = {t for task_ in doc["tasks"] for t in task_["permitted_tools"]}
    assert requested == set(TOOL_CAPABILITIES), sorted(requested ^ set(TOOL_CAPABILITIES))
    assert len(TOOL_CAPABILITIES) == 33


@pytest.mark.parametrize("tool", sorted(TOOL_CAPABILITIES))
def test_a_capability_row_points_at_code_that_exists(tool):
    """``backing`` is a citation. A citation to a file that is gone is how a table becomes marketing."""
    cap = TOOL_CAPABILITIES[tool]
    assert cap.kind and cap.outcome in mf.TOOL_OUTCOMES, tool
    if cap.backing == "no implementation":
        assert cap.outcome == "unavailable", tool
        assert cap.note, f"{tool} refuses without saying why"
        return
    for part in cap.backing.split(" / "):
        path = part.strip().split("(")[0].split(":")[0].strip()
        if not path.endswith(".py"):
            continue
        assert (SRC_ROOT / path).is_file(), f"{tool}: {path} does not exist"


def test_the_resolver_narrows_and_never_invents(doc):
    rows = resolve_tools(sorted({t for task_ in doc["tasks"] for t in task_["permitted_tools"]}))
    assert [r["tool"] for r in rows] == sorted(TOOL_CAPABILITIES)
    assert {r["status"] for r in rows} <= set(mf.TOOL_OUTCOMES)
    # A name nobody audited comes back as an explicit refusal rather than being dropped.
    ghost = resolve_tools(["academic_search", "quantum_peer_review"])
    assert [g["status"] for g in ghost] == ["gated", "unavailable"]
    assert "never been audited" in ghost[1]["note"]
    assert resolve_tools([]) == []


def test_the_recorded_capability_split_is_the_one_the_document_says():
    """Three names have no implementation. That number may only change with the document and §L."""
    outcome = {tool: cap.outcome for tool, cap in TOOL_CAPABILITIES.items()}
    assert sorted(t for t, o in outcome.items() if o == "unavailable") == [
        "authorised_legal_database_search", "manuscript_diff", "thesis_repository_search"]
    assert sorted(t for t, o in outcome.items() if o == "gated") == [
        "academic_search", "academic_search_preview", "deduplicate_by_identifier",
        "evidence_ledger_write_draft", "gap_assessment_write", "submission_package_generate",
        "venue_risk_assessment"]
    assert sum(1 for o in outcome.values() if o == "available") == 23


def test_no_capability_advertises_a_provider_the_platform_never_declared():
    assert undeclared_providers() == []
    for cap in TOOL_CAPABILITIES.values():
        for pid in cap.provider_ids:
            assert pid in {p.value for p in ProviderId}, f"{cap.tool}: {pid}"


def test_the_gating_of_a_capability_survives_an_environment_that_cannot_satisfy_it():
    """The same table read against the running environment must demote, never promote."""
    free = resolve_tools(sorted(TOOL_CAPABILITIES))
    narrowed = resolve_tools(sorted(TOOL_CAPABILITIES), get_settings())
    rank = {"available": 0, "gated": 1, "unavailable": 2}
    for before, after in zip(free, narrowed):
        assert before["tool"] == after["tool"]
        assert rank[after["status"]] >= rank[before["status"]], before["tool"]
    assert {r["tool"] for r in narrowed if r["status"] == "unavailable"} == {
        r["tool"] for r in free if r["status"] == "unavailable"}


def test_every_role_resolves_to_a_registered_agent_or_a_declared_deterministic_step():
    roster = set(registered_agents())
    assert len(roster) == 12, "the agent roster changed size; §E of the doc needs the same read"
    for role, resolution in ROLE_RESOLUTIONS.items():
        row = resolve_role(role)
        assert row["available"] is (resolution.kind != "unavailable"), role
        if resolution.kind == "agent":
            assert resolution.agent in roster, f"{role} -> {resolution.agent} is not registered"
        else:
            assert resolution.agent == "", role
            assert resolution.kind in ("deterministic", "unavailable"), role
        assert resolution.note or resolution.evidence, role


def test_an_unrecorded_role_is_reported_as_unavailable_instead_of_collapsing_onto_something():
    row = resolve_role("literature_scout")
    assert row["available"] is False
    assert row["kind"] == "unrecorded"
    assert "declared_role_unavailable" in row["note"]


def test_every_task_type_compiles_onto_a_step_that_still_exists_and_is_registered(doc):
    assert set(mf.BASE_STEP_BY_TASK_TYPE) == set(mf.TASK_TYPES)
    overview = {row["code"]: row for row in mf.workflow_overview()}
    handlers = mf.registered_handlers()
    for task_type, code in mf.BASE_STEP_BY_TASK_TYPE.items():
        assert code in overview, f"{task_type} -> {code} is gone from the workflow"
        assert overview[code]["handler"] in handlers, f"{code} has no registered handler"
        assert task_type in mf.PARTIAL_COVERAGE, f"{task_type} claims full coverage silently"


def test_the_manifest_states_match_the_domain_projection_it_is_checked_against(doc):
    from legalresearch.domain.task_states import MANIFEST_STATES

    states = doc["runtime_state_contract"]["allowed_runtime_states"]
    assert tuple(states) == MANIFEST_STATES
    assert set(mf.STATE_EVENTS) == set(states)
    assert set(doc["observability"]["emit_events"]) <= set(mf.DECLARED_EVENTS)
    assert set(mf.DECLARED_EVENTS) == set(doc["observability"]["emit_events"])
    assert len(doc["observability"]["required_audit_fields"]) == 11 == len(mf.REQUIRED_AUDIT_FIELDS)


def test_the_runtime_fields_the_document_forbids_editing_have_real_homes():
    """``storage: database`` is a claim. Every destination named must be a column that exists now."""
    from legalresearch.db.models_core import ResearchTask
    from legalresearch.db.models_cost import LlmCall
    from legalresearch.db.models_output import ExportArtifact
    from legalresearch.db.models_queue import RunEvent, RunQueue

    models = {"ResearchTask": ResearchTask, "RunQueue": RunQueue, "RunEvent": RunEvent,
              "LlmCall": LlmCall, "ExportArtifact": ExportArtifact}
    assert set(mf.RUNTIME_FIELD_DESTINATIONS) == {
        "current_status", "attempt_count", "worker_id", "lease_expires_at", "started_at",
        "completed_at", "error_details", "execution_events", "result_artifact_id",
        "actual_token_usage", "actual_cost"}
    deferred = []
    for field, dest in mf.RUNTIME_FIELD_DESTINATIONS.items():
        model_name, _, attribute = dest["attribute"].partition(".")
        assert model_name in models, field
        assert hasattr(models[model_name], attribute), (
            f"{field} claims to live at {dest['attribute']}, which does not exist")
        assert dest["note"], f"{field} names a column without saying what else holds it"
        if dest.get("phase"):
            # The interim column exists; the field's *declared* home is later work, and the note says
            # so. When that work lands, the note is what gets rewritten -- this table must never
            # cite a column the schema does not have, even for one commit.
            assert dest["phase"].startswith("Phase "), field
            assert "until" in dest["note"].lower() or "arrives" in dest["note"].lower() \
                or "needs" in dest["note"].lower(), field
            deferred.append(field)
    assert deferred == [], (
        "every runtime field the document forbids editing now names a column that exists; a phase "
        "marker left on one of them means the table cites a home the schema does not have, and a "
        "field deferred after its column landed would claim less than the schema does")


def test_the_platform_state_vocabulary_was_not_grown_for_the_manifest():
    """The manifest's twelve states are a projection, not twelve new enum members."""
    from legalresearch.domain.task_states import MANIFEST_STATES

    assert len(TaskStatus) == 8
    assert not {s.name for s in TaskStatus} & {"READY", "CLAIMED", "VALIDATING", "RETRY_WAIT",
                                               "CANCELLED", "NEEDS_HUMAN_REVIEW"}
    assert not {s.value for s in TaskStatus} & set(MANIFEST_STATES)


# ----------------------------------------------------------------------- documentation parity


def test_section_L_lists_exactly_the_tools_the_resolver_audits():
    """``docs/MANIFEST_ORCHESTRATION.md`` is the human-facing half of the same table."""
    table = DOC_PATH.read_text(encoding="utf-8").split("## L. Capability map", 1)[1]
    table = table.split("## Conflicts between", 1)[0]
    listed = set(re.findall(r"^\| `([a-z0-9_]+)` \|", table, flags=re.MULTILINE))
    assert listed == set(TOOL_CAPABILITIES), sorted(listed ^ set(TOOL_CAPABILITIES))
