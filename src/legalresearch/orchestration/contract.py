"""Whether a finished task actually produced what its manifest said it would.

``config/tasks.json`` gives every task an ``output_contract`` (an ``artifact_type``, a format, and the
fields the deliverable must carry) plus a list of ``quality_checks``. A step reaching ``COMPLETED``
proves the handler returned; it does not prove the document was honoured. This module is the
difference, and it is deliberately the only place that decides it: ``services/tasks.py`` asks one
question -- may this task's dependents start? -- and the answer is computed here from persisted values.

Two rules make that answer worth reading:

**Nothing is inferred into existence.** A required field is present only if a caller handed over a
value for it, and the caller (the service layer, which can read rows) hands over only what a column,
a payload key, or a stored file actually holds. A field nobody can source is listed in
``missing_fields`` with ``source: null``, which is a statement about this build, not a placeholder to
be filled in later by a grep.

**An unrunnable check is never a passed check.** The manifest names 34 quality checks. Twelve of them
restate a proposition ``services/readiness.py`` already evaluates and persists, so their verdict is
*reused* -- with the readiness check id and the assessment version it came from attached. The rest
have no implementation here and are recorded as ``declared_unimplemented``. Reusing a verdict is not
running a check, and the report says so in the same field either way.

This module is pure: no database, no models, no session. The layer guard keeps it that way
(``scripts/check_architecture.py`` allows no new ``legalresearch.db`` import under ``orchestration``),
which is also why the caller passes values in rather than reaching for rows itself.
"""
from __future__ import annotations

from typing import Any

#: The formats this build can persist an artifact *as*. A manifest may name another; the honest answer
#: is that the platform would store JSON and label it something it is not.
SUPPORTED_FORMATS: tuple[str, ...] = ("application/json",)

#: A field holding one of these produced nothing worth handing to the next task. ``0`` and ``False``
#: are deliberately *not* empty: a search that found zero records is a result, not an omission.
EMPTY_VALUES: tuple[Any, ...] = (None, "", [], {}, ())

#: The readiness verdicts a declared check can be reused from, keyed by the manifest's own check name.
#: Each entry says which ``readiness._check`` id measures the same proposition, because the manifest
#: and the readiness rubric were written by different hands and use different words for one fact.
#: Mapping several names onto one id is honest as long as the report names the id it borrowed, which
#: ``_reused`` does on every line.
READINESS_REUSE: dict[str, str] = {
    # "the citations in the draft resolve" and "citation integrity has no blocking issues" are one
    # proposition measured over the same manuscript sections.
    "citation_resolution_check": "citation_integrity",
    # Every evidence-link check asks whether claims are backed; the rubric counts claims with zero
    # supporting evidence rows, which is the same failure seen from the other side.
    "evidence_link_validation": "claims_have_evidence",
    "claim_evidence_coverage_check": "claims_have_evidence",
    "claim_traceability_check": "claims_have_evidence",
    "supporting_evidence_check": "claims_have_evidence",
    # A named human verified the claim; that is the whole of "independent review" as this build can
    # evidence it (``peer_review_on_file`` would be a weaker and misleading reuse: it is simulated).
    "independent_review": "claims_human_verified",
    # The four authority-register checks all reduce to the one verdict ``legal.statutes`` can give:
    # no authority is relied on while its status is still unconfirmed.
    "authority_identifier_check": "authorities_confirmed",
    "jurisdiction_check": "authorities_confirmed",
    "date_currency_check": "authorities_confirmed",
    "procedural_status_check": "authorities_confirmed",
    # Venue legitimacy with a dated record is what "the venue source is fresh" can mean locally.
    "venue_source_freshness_check": "journal_legitimacy",
    "legitimacy_evidence_check": "journal_legitimacy",
}

#: Checks this module itself runs, rather than reuses or declares. ``schema_validation`` *is* the
#: field-by-field pass below, so a manifest asking for it gets a verdict computed here.
SELF_RUN_CHECKS: frozenset[str] = frozenset({"schema_validation"})

#: The readiness ids whose failure means the artifact should not pass to the next task. Mirrors
#: ``readiness.CRITICAL_CHECKS`` for the subset a task contract can borrow; a borrowed verdict that
#: says FAIL is a real signal, and treating it as advisory would be the fabrication this avoids.
BLOCKING_REUSED: frozenset[str] = frozenset({"citation_integrity", "claims_have_evidence",
                                             "authorities_confirmed"})

#: The statuses ``readiness._check`` can record, kept here so a typo in the other module shows up as
#: an unexpected status rather than silently reading as "not a failure".
READINESS_STATUSES: frozenset[str] = frozenset({"PASS", "FAIL", "UNKNOWN", "NOT_RUN"})


def field_state(value: Any) -> str:
    """``absent`` (nothing was found for it) / ``empty`` (found, holds nothing) / ``present``."""
    if value is None:
        return "absent"
    return "empty" if value in EMPTY_VALUES else "present"


def state_after_empty_ok(value: Any, name: str, vouched: frozenset[str]) -> str:
    """``present`` when the field holds something, or when an empty list is itself the finding.

    ``vouched`` comes from the caller: the code that read the rows is the only place that knows
    whether "no rows" means "nothing is unresolved" or "nobody looked". A field outside ``vouched``
    keeps the strict reading, so an empty ``authorities`` list stays the failure it is.
    """
    state = field_state(value)
    if state == "empty" and name in vouched:
        return "present"
    return state


def artifact_body(output: Any, artifact_type: str) -> tuple[dict[str, Any], str]:
    """The part of a step's output that *is* the artifact, and how it was recognised.

    A manifest step is compiled onto an existing pipeline handler, and handlers return their own
    summary keys. So the body is the nested ``output[artifact_type]`` when a handler wrote one, and
    the whole payload otherwise. Both cases are reported, because "the handler named its output after
    the artifact" and "we treated whatever it returned as the artifact" are different facts.
    """
    if not isinstance(output, dict):
        return {}, "output was not a mapping"
    nested = output.get(artifact_type)
    if isinstance(nested, dict) and nested:
        return dict(nested), f"output_payload[{artifact_type!r}]"
    return dict(output), "output_payload (whole step output)"


def _reused(name: str, verdicts: dict[str, Any]) -> dict[str, Any]:
    """A verdict the platform already holds, attached to the check that asked for it."""
    readiness_id = READINESS_REUSE[name]
    row = verdicts.get(readiness_id)
    if not isinstance(row, dict):
        return {"name": name, "status": "not_run", "readiness_check": readiness_id,
                "detail": (f"reuses readiness check {readiness_id!r}, which has no persisted verdict "
                           "for this project: no ReadinessAssessment row carries it")}
    status = str(row.get("status") or "UNKNOWN").upper()
    if status not in READINESS_STATUSES:
        status = "UNKNOWN"
    mapped = {"PASS": "passed", "FAIL": "failed"}.get(status, "not_run")
    return {"name": name, "status": mapped, "readiness_check": readiness_id,
            "readiness_status": status,
            "detail": (f"reused from readiness check {readiness_id} (severity "
                       f"{row.get('severity') or 'unrecorded'}): "
                       f"{str(row.get('evidence') or 'no evidence recorded')[:400]}"),
            "as_of": str(row.get("as_of") or "")}


def validate_contract(contract: dict[str, Any], *, quality_checks: list[str] | None = None,
                      gate_behavior: str = "", output: Any = None,
                      collected: dict[str, Any] | None = None,
                      sources: dict[str, str] | None = None,
                      verdicts: dict[str, Any] | None = None,
                      not_emitted: list[str] | None = None,
                      empty_ok: list[str] | None = None) -> dict[str, Any]:
    """Judge one finished task against one declared output contract.

    ``contract`` is ``Task.output_contract.model_dump()``. ``collected`` supplies values for fields the
    handler did not write, as produced by the service layer reading stored rows; ``sources`` says where
    each collected value came from, and is copied into the report verbatim so a reviewer can re-find
    it. ``verdicts`` maps a ``readiness`` check id to the persisted ``{"status","evidence","severity"}``
    row for this project. ``not_emitted`` is the field list this build has already published as
    something its step does not produce (``manifest.PARTIAL_COVERAGE``). ``empty_ok`` names the fields
    whose *empty* value is a finding rather than an omission.

    Returns the report that is stored on the artifact and on the task row. ``ok`` is the strict answer
    to "did this deliver everything the document lists" and ``pass_to_dependents`` is the scheduler's
    answer to "may the next task start"; they differ only where the shortfall was declared in advance,
    which is the whole point of keeping them apart.
    """
    artifact_type = str(contract.get("artifact_type") or "")
    fmt = str(contract.get("format") or "")
    required = [str(f) for f in (contract.get("required_fields") or [])]
    collected = dict(collected or {})
    sources = dict(sources or {})
    verdicts = dict(verdicts or {})
    excused = {str(f) for f in (not_emitted or [])}
    vouched = {str(f) for f in (empty_ok or [])} & set(required)
    body, body_origin = artifact_body(output, artifact_type)

    fields: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    for name in required:
        if name in body:
            value, origin = body[name], body_origin
        elif name in collected:
            value, origin = collected[name], sources.get(name, "collected by the service layer")
        else:
            value, origin = None, ""
        state = state_after_empty_ok(value, name, vouched)
        fields[name] = {"state": state, "source": origin or None,
                        "value_empty": field_state(value) == "empty",
                        "empty_is_a_result": state == "present" and field_state(value) == "empty",
                        "declared_not_emitted": name in excused and state != "present"}
        if state != "present":
            missing.append(name)

    # A field the platform already says it cannot produce is a reported shortfall, not a new failure.
    # Anything else that is missing -- including every field the step itself was supposed to write --
    # stops the graph, which is the difference between a documented gap and a silently ignored one.
    blocking_missing = [name for name in missing if name not in excused]
    format_ok = fmt in SUPPORTED_FORMATS
    checks: list[dict[str, Any]] = []
    failed: list[str] = []
    unimplemented: list[str] = []
    for name in [str(c) for c in (quality_checks or [])]:
        if name in SELF_RUN_CHECKS:
            passed = not blocking_missing
            checks.append({"name": name, "status": "passed" if passed else "failed",
                           "detail": (f"schema validation is this module's own field pass: "
                                      f"{len(required) - len(missing)}/{len(required)} declared "
                                      f"field(s) hold a value" if passed else
                                      f"no value for {', '.join(blocking_missing)}")})
            if not passed:
                failed.append(name)
            continue
        if name in READINESS_REUSE:
            row = _reused(name, verdicts)
            checks.append(row)
            if row["status"] == "failed" and row.get("readiness_check") in BLOCKING_REUSED:
                failed.append(name)
            elif row["status"] == "not_run":
                unimplemented.append(name)
            continue
        checks.append({"name": name, "status": "declared_unimplemented",
                       "detail": ("the manifest declares this check and this build does not implement "
                                  "it; it is recorded as unrun, never as passed")})
        unimplemented.append(name)

    ok = bool(artifact_type) and format_ok and not missing and not failed
    reasons: list[str] = []
    if not artifact_type:
        reasons.append("the contract names no artifact type")
    if not format_ok:
        reasons.append(f"format {fmt!r} is not one this build persists "
                       f"({', '.join(SUPPORTED_FORMATS)})")
    if blocking_missing:
        reasons.append("no value for " + ", ".join(blocking_missing))
    if failed:
        reasons.append("declared check(s) failed: " + ", ".join(failed))

    # `continue_with_flags` is the document's own instruction about what to do when a check cannot be
    # satisfied: carry the flags forward instead of stopping. It does not turn a failure into a pass --
    # `ok` above stays False and every flag below is still written to the artifact -- it only moves the
    # decision from "stop the graph" to "stop and tell someone". A failed *format* is not a flag: an
    # artifact stored as the wrong kind of thing has nothing to carry forward.
    pass_on = ok or (format_ok and not failed and not blocking_missing
                     and (bool(excused & set(missing))
                          or gate_behavior == "continue_with_flags"))
    return {
        "artifact_type": artifact_type,
        "format": fmt,
        "format_supported": format_ok,
        "ok": ok,
        "pass_to_dependents": pass_on,
        "gate_behavior": gate_behavior,
        "fields": fields,
        "missing_fields": missing,
        "blocking_fields": blocking_missing,
        "declared_not_emitted": sorted(excused & set(missing)),
        "checks": checks,
        "failed_checks": failed,
        "checks_not_run": unimplemented,
        "blocking_reasons": reasons,
        "body_origin": body_origin,
        "note": ("the contract is satisfied by values this build can point at" if ok else
                 ("refused: " + "; ".join(reasons) if not pass_on else
                  f"carried forward with {len(missing)} recorded shortfall(s): "
                  + (", ".join(missing) or "declared checks not run"))),
    }


__all__ = ["SUPPORTED_FORMATS", "EMPTY_VALUES", "READINESS_REUSE", "SELF_RUN_CHECKS",
           "BLOCKING_REUSED", "READINESS_STATUSES", "field_state", "state_after_empty_ok",
           "artifact_body", "validate_contract"]
