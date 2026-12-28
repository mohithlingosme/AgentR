"""Compiling the manifest into the steps the existing engine already knows how to run.

Critical tier: this is where a document becomes an execution plan, so the failure modes worth
pinning are the ones that would let a plan run *anyway* -- an ordering cycle that sorts into silence,
a task nothing can reach, a dependency waiting for an artifact nobody writes, an approval the
compiler quietly dropped, and a step code that collides with the workflow's own 47.

Nothing here executes a task. Phase 1's deliverable is a compiled, inspectable graph plus its full gap
list; the gap list is asserted with the same seriousness as the plan, because the gaps are the honest
part of the answer.
"""
from __future__ import annotations

import copy
import re
from typing import Any

import pytest

from legalresearch.domain.enums import ApprovalGate, CostClass, StageId, TaskKind
from legalresearch.orchestration import manifest as mf
from legalresearch.orchestration.engine import Step
from legalresearch.orchestration.manifest import (
    ManifestRejected,
    compile_graph,
    validate_manifest,
)
from legalresearch.orchestration.manifest_authority import NON_NEGOTIABLE_TOOLS


@pytest.fixture(scope="module")
def graph():
    return compile_graph(validate_manifest(mf.load_manifest()))


@pytest.fixture
def plan() -> dict[str, Any]:
    return copy.deepcopy(mf.load_manifest())


def compiled(document: dict[str, Any]):
    return compile_graph(validate_manifest(document))


# ----------------------------------------------------------------------- the plan as compiled


def test_the_document_compiles_into_the_engine_step_type(graph):
    steps = graph.steps()
    assert len(steps) == 8
    assert all(isinstance(step, Step) for step in steps)
    assert [step.code for step in steps] == graph.order
    assert graph.manifest is not None


def test_the_order_is_topological_over_the_declared_edges(graph):
    position = {tid: i for i, tid in enumerate(graph.order)}
    assert len(graph.edges) == 10  # exactly the dependency rows the eight tasks declare
    for src, dst in graph.edges:
        assert position[src] < position[dst], (src, dst)
    assert graph.entry == ("TASK-001",)
    assert graph.terminal == ("TASK-008",)


def test_the_diamond_keeps_its_shape(graph):
    """TASK-004 joins the two branches; TASK-006 and TASK-007 both wait on it."""
    deps = {tid: {d.task_id for d in graph.nodes[tid].task.dependencies} for tid in graph.order}
    assert deps["TASK-004"] == {"TASK-002", "TASK-003"}
    assert deps["TASK-006"] == {"TASK-005", "TASK-004"}
    assert deps["TASK-007"] == {"TASK-006", "TASK-004"}
    assert deps["TASK-001"] == set()


def test_no_manifest_step_code_collides_with_the_existing_workflow(graph):
    """``uq_task_project_code`` is the idempotency guard, so a collision would be a silent reuse."""
    existing = {row["code"] for row in mf.workflow_overview()}
    assert existing, "the workflow overview came back empty; nothing here would mean anything"
    assert not {step.code for step in graph.steps()} & existing


def test_every_step_inherits_stage_kind_cost_and_handler_from_the_step_it_compiles_onto(graph):
    overview = {row["code"]: row for row in mf.workflow_overview()}
    handlers = mf.registered_handlers()
    for node in graph.nodes.values():
        base = overview[node.base_step_code]
        step = node.step
        assert step.stage is StageId[base["stage"]], node.task_id
        assert step.kind is TaskKind[base["kind"]], node.task_id
        assert step.cost_class is CostClass[base["cost_class"]], node.task_id
        assert step.handler == base["handler"], node.task_id
        assert step.handler in handlers, node.task_id
        assert step.agent == str(base["agent"] or ""), node.task_id
        assert step.resumable is True, node.task_id
        assert node.task.task_type in mf.PARTIAL_COVERAGE, (
            f"{node.task_id} inherits a step whose coverage was never written down")


def test_the_document_owns_its_own_limits_and_the_clamps_hold(graph, plan):
    for node in graph.nodes.values():
        declared = next(t for t in plan["tasks"] if t["task_id"] == node.task_id)["execution"]
        assert node.step.max_attempts == max(1, min(declared["max_attempts"], 10)), node.task_id
        assert node.step.timeout_seconds == max(1, min(declared["timeout_seconds"], 7200)), node.task_id
        assert node.step.depends_on == tuple(d["task_id"] for d in
                                             next(t for t in plan["tasks"]
                                                  if t["task_id"] == node.task_id)["dependencies"])
    # TASK-001/004 declare 2 attempts, the rest 3: the per-task value wins over defaults.max_attempts.
    assert graph.nodes["TASK-001"].step.max_attempts == 2
    assert graph.nodes["TASK-003"].step.max_attempts == 3
    assert plan["defaults"]["max_attempts"] == 3


def test_idempotency_keys_are_per_step_stable_and_distinct(graph):
    keys = {step.code: step.idempotency_key() for step in graph.steps()}
    assert len(set(keys.values())) == 8
    assert keys == {step.code: step.idempotency_key() for step in graph.steps()}
    for node in graph.nodes.values():
        # The document's own key template travels with the step; the engine digests the payload.
        assert node.step.payload["idempotency_key_template"] == node.task.execution.idempotency_key


def test_the_payload_carries_what_the_handler_will_need(graph):
    import json

    for node in graph.nodes.values():
        payload = node.step.payload
        assert payload["manifest_task"] is True
        assert payload["task_id"] == node.task_id
        assert payload["worker_pool"] == node.task.execution.worker_pool
        assert payload["max_parallel_instances"] == node.task.execution.max_parallel_instances
        assert payload["permitted_tools"] == sorted(node.task.permitted_tools)
        assert payload["prohibited_actions"] == sorted(set(node.task.prohibited_actions))
        assert payload["output_contract"]["artifact_type"] == node.task.output_contract.artifact_type
        assert payload["output_contract"]["required_fields"] == \
            node.task.output_contract.required_fields
        assert payload["inputs"], node.task_id
        assert payload["failure_policy"]["on_failure"] == node.task.failure_policy.on_failure
        json.dumps(payload, default=str)  # a payload the queue cannot serialise cannot be enqueued


# ----------------------------------------------------------------------- authority the plan cannot grant


def test_a_required_gate_survives_compilation_and_a_non_gate_never_invents_one(graph):
    for node in graph.nodes.values():
        required = bool(node.task.human_gate.required)
        assert node.step.requires_approval is required, node.task_id
        if required:
            gate = node.step.payload["human_gate"]
            assert gate["approval_type"] == node.task.human_gate.approval_type
            assert gate["behavior"] == node.task.human_gate.gate_behavior
        else:
            assert node.step.approval_gate is None, node.task_id
            assert node.step.payload["human_gate"] == {}, node.task_id


def test_every_approval_type_the_document_uses_is_a_real_gate(graph):
    """The five mapped approval types all compile onto an `ApprovalGate` the engine can enforce.

    TASK-003 and TASK-005 used to compile with `approval_gate=None` and a stated gap, because the
    gates they ask for did not exist. Phase 3 added both members *with* their enforcement site (the
    step check below plus `test_task_gates.py` and the adversarial gate suite), so a manifest run of
    this document can no longer walk past a gate the researcher asked for.
    """
    by_gate = {tid: graph.nodes[tid] for tid in
               ("TASK-003", "TASK-005", "TASK-006", "TASK-007", "TASK-008")}
    assert [n.step.approval_gate for n in by_gate.values()] == [
        ApprovalGate.PRIMARY_AUTHORITY_REVIEW, ApprovalGate.RESEARCH_GAP_AND_CONTRIBUTION,
        ApprovalGate.FINAL_THESIS, ApprovalGate.FINAL_MANUSCRIPT, ApprovalGate.JOURNAL_SELECTION]
    for tid, node in by_gate.items():
        assert node.step.requires_approval is True, tid
        assert node.gate["declared"] is True, tid
        assert node.gate["gate"] == node.step.approval_gate.value, tid
        assert not any(g["code"] in ("gate_not_declared", "gate_pending_implementation")
                       for g in node.gaps), tid
    # The tasks with no human gate stay that way; a gate is not inferred from a task type.
    for tid in ("TASK-001", "TASK-002", "TASK-004"):
        assert graph.nodes[tid].step.approval_gate is None, tid


def test_an_approval_type_with_no_enforced_gate_stays_a_gap(plan, monkeypatch):
    """The guard the committed document no longer needs must still bite for the next one.

    Today every approval type in `tasks.json` has a gate behind it, which makes the `declared=False`
    branch untested by the real file. Minting an enum member because a document asked for one is the
    failure this branch exists to prevent, so it is proven against a synthetic pending type rather
    than left as dead code.
    """
    monkeypatch.setitem(mf.APPROVAL_TYPES, "a_gate_nobody_enforced_yet",
                        {"gate": "SOME_FUTURE_GATE", "declared": False, "phase": "Phase 9"})
    task = next(t for t in plan["tasks"] if t["task_id"] == "TASK-003")
    task["human_gate"]["approval_type"] = "a_gate_nobody_enforced_yet"
    node = compiled(plan).nodes["TASK-003"]
    assert node.step.approval_gate is None
    assert node.gate["declared"] is False
    assert any(g["code"] == "gate_not_declared" and "Phase 9" in g["detail"] for g in node.gaps)
    cross = [g for g in compiled(plan).gaps if g["code"] == "gate_pending_implementation"]
    assert [g["task_ids"] for g in cross] == [["TASK-003"]]


def test_prohibitions_are_never_dropped_between_document_and_step(graph, plan):
    for declared in plan["tasks"]:
        node = graph.nodes[declared["task_id"]]
        assert set(node.step.payload["prohibited_actions"]) == set(declared["prohibited_actions"])
        # Nothing the document forbids may arrive in the tool list it is handed.
        requested = set(declared["permitted_tools"])
        assert not requested & NON_NEGOTIABLE_TOOLS, declared["task_id"]


def test_resolving_tools_never_promotes_an_unavailable_capability(graph):
    rows = {row["tool"]: row for node in graph.nodes.values() for row in node.tools}
    assert {"authorised_legal_database_search", "manuscript_diff",
            "thesis_repository_search"} <= set(rows)
    for tool, row in rows.items():
        assert row["status"] in mf.TOOL_OUTCOMES, tool
    unavailable = {t for t, r in rows.items() if r["status"] == "unavailable"}
    assert unavailable == {"authorised_legal_database_search", "manuscript_diff",
                           "thesis_repository_search"}
    for node in graph.nodes.values():
        for row in node.tools:
            if row["status"] != "unavailable":
                continue
            assert any(g["code"] == "capability_unavailable"
                       and g["detail"].startswith(f"{row['tool']}: ") for g in node.gaps), row["tool"]
            assert row["note"], row["tool"]


# ----------------------------------------------------------------------- refusals at compile time


def test_a_cycle_is_named_as_a_path_not_just_denied(plan):
    """TASK-001 waits on TASK-008, which transitively waits on TASK-001."""
    task = plan["tasks"][0]
    task["dependencies"] = [{"task_id": "TASK-008", "required_output": "publication_readiness_bundle",
                             "condition": "validated"}]
    task["inputs"].append({"name": "package", "type": "artifact_ref",
                           "from_task": "TASK-008", "required": True})
    with pytest.raises(ManifestRejected) as raised:
        compiled(plan)
    assert raised.value.code == "manifest_dependency_cycle"
    path = raised.value.detail["path"]
    assert len(path) >= 3, f"a two-node 'cycle' would be a self-edge, not this loop: {path}"
    assert path[0] == path[-1], f"the reported path does not close: {path}"
    declared = {node.task_id for node in graph_nodes(plan)}
    assert set(path) <= declared, path
    assert "TASK-001" in path and "TASK-008" in path


def graph_nodes(document: dict[str, Any]):
    """The task ids a document declares, without compiling (used to check a reported cycle path)."""
    return validate_manifest(document).tasks


def test_a_task_no_entry_reaches_is_refused_rather_than_run_last(plan):
    orphan = copy.deepcopy(plan["tasks"][0])
    orphan["task_id"] = "TASK-009"
    orphan["dependencies"] = []
    orphan["inputs"] = [i for i in orphan["inputs"] if not i.get("from_task")]
    plan["tasks"].append(orphan)
    plan["workflows"][0]["task_ids"].append("TASK-009")
    with pytest.raises(ManifestRejected) as raised:
        compiled(plan)
    assert raised.value.code == "manifest_graph_unreachable"
    assert raised.value.detail["tasks"] == ["TASK-009"]
    assert raised.value.detail["entry"] == ["TASK-001"]


def test_a_task_that_never_reaches_a_terminal_is_refused_too(plan):
    """Forward reachability alone would let a side branch finish a run nobody declared."""
    leaf = copy.deepcopy(plan["tasks"][0])
    leaf["task_id"] = "TASK-009"
    leaf["dependencies"] = [{"task_id": "TASK-001", "required_output": "search_strategy",
                             "condition": "validated"}]
    leaf["inputs"] = [i for i in leaf["inputs"] if not i.get("from_task")]
    leaf["inputs"].append({"name": "strategy", "type": "artifact_ref", "from_task": "TASK-001",
                           "required": True})
    plan["tasks"].append(leaf)
    plan["workflows"][0]["task_ids"].append("TASK-009")
    with pytest.raises(ManifestRejected) as raised:
        compiled(plan)
    assert raised.value.code == "manifest_graph_unreachable"
    assert raised.value.detail["tasks"] == ["TASK-009"]
    assert raised.value.detail["terminal"] == ["TASK-008"]


@pytest.mark.parametrize("code", [
    pytest.param("TASK-001", id="entry-waits-on-its-own-output"),
    pytest.param("TASK-008", id="terminal-waits-on-its-own-output"),
])
def test_a_dependency_on_a_differently_named_output_cannot_be_satisfied(plan, code):
    task = next(t for t in plan["tasks"] if t["task_id"] == code)
    other = next(t for t in plan["tasks"] if t["task_id"] != code)
    task["dependencies"] = [{"task_id": other["task_id"],
                             "required_output": other["output_contract"]["artifact_type"] + "_x",
                             "condition": "validated"}]
    with pytest.raises(ManifestRejected) as raised:
        compiled(plan)
    assert raised.value.code == "manifest_contract_mismatch"
    assert raised.value.detail["declared_output"] == other["output_contract"]["artifact_type"]


def test_a_handler_that_no_module_registered_stops_the_compile(plan, monkeypatch):
    """The registry is the truth about what can run; an empty one must not compile into a no-op."""
    monkeypatch.setattr(mf, "registered_handlers", lambda: {})
    with pytest.raises(ManifestRejected) as raised:
        compiled(plan)
    assert raised.value.code == "manifest_unregistered_handler"
    assert raised.value.detail["handler"]


def test_a_base_step_that_left_the_workflow_stops_the_compile(plan, monkeypatch):
    original = mf.workflow_overview
    monkeypatch.setattr(mf, "workflow_overview",
                        lambda: [row for row in original() if row["code"] != "S13-legal-discovery"])
    with pytest.raises(ManifestRejected) as raised:
        compiled(plan)
    assert raised.value.code == "manifest_base_step_missing"
    assert raised.value.detail["task_id"] == "TASK-003"


def test_a_rejection_reads_as_a_refusal_not_an_empty_plan(graph):
    """The API renders this shape, so it has to say which code and never pretend to be a plan."""
    with pytest.raises(ManifestRejected) as raised:
        compile_graph(validate_manifest({"schema_version": "lexresearch.task-manifest/v9"}))
    view = raised.value.view()
    assert view["code"] == "manifest_unsupported_version"
    assert view["kind"] == "validation"
    assert view["message"]
    assert set(view) == {"code", "message", "kind", "declared", "supported_major", "minor"}
    assert graph.order


# ----------------------------------------------------------------------- the gap list


def test_the_gap_list_is_complete_well_formed_and_scoped(graph):
    assert graph.gaps
    ids = {node.task_id for node in graph.nodes.values()}
    for gap in graph.gaps:
        assert set(gap) >= {"kind", "code", "task_id", "detail"}
        assert gap["task_id"] == "*" or gap["task_id"] in ids, gap
        assert re.fullmatch(r"[a-z_]+", gap["code"]), gap
        assert len(gap["detail"]) > 40, gap
    for node in graph.nodes.values():
        assert node.view()["gap_count"] == len(node.gaps)
        assert all(g["task_id"] == node.task_id for g in node.gaps)
    cross = [g for g in graph.gaps if g["task_id"] == "*"]
    assert all(g in graph.gaps for g in cross)


def test_the_gaps_name_every_shortfall_the_document_cannot_close(graph):
    """These are the honest answers from the Phase-0 audit; each must still be visible."""
    by_code: dict[str, list[dict[str, Any]]] = {}
    for gap in graph.gaps:
        by_code.setdefault(gap["code"], []).append(gap)

    assert len(by_code["contract_partially_covered"]) == 8, "one per task: the step it inherits"
    assert len(by_code["cost_limit_unset"]) == 8
    # No gate is pending any more (Phase 3), and a gate that stops being pending must stop being
    # reported: a stale shortfall line in the panel is as misleading as a hidden one.
    assert "gate_pending_implementation" not in by_code
    assert "gate_not_declared" not in by_code
    # No runtime field is waiting for a column any more (Phase 3), and the same rule applies as above.
    assert "runtime_field_pending" not in by_code
    assert {g["code"] for g in graph.gaps} >= {"input_held_outside_manifest", "role_agent_mismatch",
                                              "retry_granularity",
                                              "state_without_event", "declared_role_unavailable",
                                              "capability_unavailable"}
    # Two states have no declared event: the platform persists them, the document never promised one.
    silent = {g["detail"] for g in by_code["state_without_event"]}
    assert len(silent) == 2
    assert any("'skipped'" in d for d in silent) and any("'blocked'" in d for d in silent)
    # Refusing the three unbacked tools is the correct behaviour, and it is said out loud.
    refused = {g["detail"].split(":")[0] for g in by_code["capability_unavailable"]}
    assert refused == {"authorised_legal_database_search", "manuscript_diff",
                       "thesis_repository_search"}
    assert all("Refusing this tool is the correct behaviour" in g["detail"]
              for g in by_code["capability_unavailable"])


def test_the_inputs_the_manifest_assumes_are_reported_as_assumptions(graph):
    """Five inputs read project fields nothing in the document writes; approving a question is human."""
    held = [g for g in graph.gaps if g["code"] == "input_held_outside_manifest"]
    assert len(held) == 5
    assert sorted((g["task_id"], g["detail"].split(" reads ")[1].split(",")[0]) for g in held) == [
        ("TASK-001", "project.approved_protocol"),
        ("TASK-001", "project.approved_research_question"),
        ("TASK-003", "project.jurisdictions"),
        ("TASK-006", "project.article_type"),
        ("TASK-008", "project.publication_preferences")]
    assert any("cannot start until the value is already on the project" in g["detail"] for g in held)
    # A required input nothing writes is a blocker; an optional one is a report. Never silently both.
    for gap in held:
        assert "it is required, so" in gap["detail"] or "it is optional, so" in gap["detail"], gap
    # TASK-001 is the entry task: with both of its inputs held by a human, the run cannot self-start.
    entry = [g for g in held if g["task_id"] == "TASK-001"]
    assert len(entry) == 2
    assert all("approving a research question or protocol is an act the manifest itself forbids"
               in g["detail"] for g in entry)


def test_the_graph_gap_list_is_the_node_gaps_plus_the_cross_task_rows(graph):
    totals = sum(len(node.gaps) for node in graph.nodes.values())
    cross = [g for g in graph.gaps if g["task_id"] == "*"]
    assert totals + len(cross) == len(graph.gaps)


# ----------------------------------------------------------------------- the read-only surface


def test_describe_reports_the_same_plan_the_compiler_produced(graph):
    described = mf.describe()
    assert described["accepted"] is True
    assert described["schema_version"] == mf.MANIFEST_SCHEMA_ID
    assert described["task_count"] == 8
    assert described["counts"]["tasks"] == len(graph.order)
    assert described["counts"]["edges"] == len(graph.edges)
    assert described["counts"]["gaps"] == len(graph.gaps)
    assert described["counts"]["gates_required"] == sum(1 for n in graph.nodes.values()
                                                        if n.task.human_gate.required) == 5
    tools = described["counts"]
    assert tools["distinct_tools"] == 33
    assert tools["tools_available"] + tools["tools_gated"] + tools["tools_unavailable"] == 33
    assert [t["task_id"] for t in described["tasks"]] == graph.order
    assert described["runtime_state_contract"]["platform_states"] == list(mf.MANIFEST_STATES)
    assert described["runtime_state_contract"]["field_destinations"] == \
        mf.RUNTIME_FIELD_DESTINATIONS
    assert described["rejection_codes"] == list(mf.REJECTION_CODES)
    assert len(described["observability"]["emit_events"]) == 16


def test_describe_counts_a_tool_requested_twice_once(graph):
    """``academic_search`` is requested by several tasks; it is one capability, not three."""
    described = mf.describe()
    requested = {tool for t in graph.manifest.tasks for tool in t.permitted_tools}
    assert described["counts"]["distinct_tools"] == len(requested) == 33


def test_describe_of_a_rejected_document_says_so_without_a_plan():
    described = mf.describe({"schema_version": "lexresearch.task-manifest/v1",
                             "manifest_type": "something.else"})
    assert described == {"accepted": False,
                         "error": described["error"],
                         "gaps": [], "tasks": []}
    assert described["error"]["code"] == "manifest_type_mismatch"


def test_describe_reads_a_supplied_document_without_touching_the_committed_one(plan):
    plan["tasks"] = plan["tasks"][:1]
    plan["workflows"][0]["task_ids"] = ["TASK-001"]
    plan["workflows"][0]["terminal_task_ids"] = ["TASK-001"]
    described = mf.describe(plan)
    assert described["accepted"] is True
    assert described["task_count"] == 1
    assert described["counts"]["gates_required"] == 0
    assert len(mf.load_manifest()["tasks"]) == 8, "describe must not have written the committed file"
