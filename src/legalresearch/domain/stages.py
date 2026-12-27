"""What moving a project from one research stage to another *means*.

``StageId`` says which stages exist and the pipeline in ``orchestration/workflow.py`` says which
steps run in each one. Neither says what a change of stage *is*, and the layer that has to explain a
move — ``services.projects.set_stage``, the route on top of it, and the workbench that renders its
answer — needs the reading of the order without importing the engine that produces it. So it lives
beside the enum, as pure arithmetic over a tuple: no database, no run, nothing to configure.

The rule this module encodes is deliberately **not** a permission gate:

* moving **backwards** is normal. Research returns to screening after a draft argues badly, and a
  platform that refused it would be lying about the workflow it supports;
* moving **forward more than one stage** is allowed too, because a researcher may run a single
  later step against a project they started elsewhere. What is *not* allowed is for the jump to be
  invisible: :func:`classify_move` names the stages that were passed over so the caller, the audit
  row and the workbench all see that the project skipped work rather than completed it.

Direction is therefore recorded, not enforced. What is enforced upstream is that the target is one
of the 16 documented stages and that the writer saw the stage it is replacing.
"""
from __future__ import annotations

from legalresearch.domain.enums import StageId

#: The 16 stages in the order the pipeline runs them. Taken from the enum's declaration order;
#: ``tests/test_stage_transitions.py`` pins it against ``build_workflow()`` so the two cannot drift
#: apart and leave the workbench describing a different workflow than the engine runs.
STAGE_ORDER: tuple[str, ...] = tuple(str(stage) for stage in StageId)

_RANK: dict[str, int] = {name: index for index, name in enumerate(STAGE_ORDER)}

#: The four kinds of move a stage change can be. Shipped in the response and the audit row.
STAY = "stay"
ADVANCE = "advance"
SKIP_FORWARD = "skip_forward"
REVISIT = "revisit"

#: One line per kind, phrased for the researcher who made the move.
_MOVE_NOTE = {
    STAY: "the project was already at this stage, so nothing moved",
    ADVANCE: "one stage forward, in the order the pipeline runs them",
    SKIP_FORWARD: "forward past stages with no recorded work here: the jump is on the record, "
                  "not the progress",
    REVISIT: "back to an earlier stage, which research does routinely; work already recorded "
             "for the later stages stands",
}


def stage_rank(stage: object) -> int:
    """Position of ``stage`` in the documented order, or -1 when it is not one of the 16.

    Case- and separator-insensitive so ``"literature discovery"``, ``"literature_discovery"`` and
    ``"LITERATURE_DISCOVERY"`` all read as the same stage — the same tolerance the HTTP layer
    applies when it coerces a caller's value.
    """
    text = str(stage or "").strip().upper().replace(" ", "_").replace("-", "_")
    return _RANK.get(text, -1)


def is_stage(stage: object) -> bool:
    return stage_rank(stage) >= 0


def next_stage(stage: object) -> str:
    """The stage after ``stage`` in the pipeline, or "" after the last one."""
    index = stage_rank(stage)
    if index < 0 or index + 1 >= len(STAGE_ORDER):
        return ""
    return STAGE_ORDER[index + 1]


def previous_stage(stage: object) -> str:
    """The stage before ``stage``, or "" when it is the first (or unknown)."""
    index = stage_rank(stage)
    if index <= 0:
        return ""
    return STAGE_ORDER[index - 1]


def stages_between(current: object, target: object) -> list[str]:
    """The stages passed over by a forward move from ``current`` to ``target``.

    Empty for a stay, a one-step advance, or any backward move — skipping nothing is the normal
    case, and an empty list is what tells a reader that.
    """
    from_rank, to_rank = stage_rank(current), stage_rank(target)
    if from_rank < 0 or to_rank < 0:
        return []
    if to_rank - from_rank < 2:
        return []
    return list(STAGE_ORDER[from_rank + 1:to_rank])


def classify_move(current: object, target: object) -> dict[str, object]:
    """Describe a stage change: its kind, its distance, and what it passed over.

    Unknown inputs are reported rather than rejected (``kind`` stays with the caller's values and
    ``rank`` is -1) because the service validates the target first; this function's job is the
    explanation, not the gate.
    """
    from_rank, to_rank = stage_rank(current), stage_rank(target)
    distance = to_rank - from_rank
    if to_rank < 0 or from_rank < 0:
        kind = STAY if str(current or "") == str(target or "") else SKIP_FORWARD
    elif distance == 0:
        kind = STAY
    elif distance > 0:
        kind = ADVANCE if distance == 1 else SKIP_FORWARD
    else:
        kind = REVISIT
    return {
        "kind": kind,
        "from": str(current or ""),
        "to": str(target or ""),
        "from_rank": from_rank,
        "to_rank": to_rank,
        "distance": distance,
        "skipped": stages_between(current, target),
        "note": _MOVE_NOTE[kind],
    }


__all__ = [
    "ADVANCE",
    "REVISIT",
    "SKIP_FORWARD",
    "STAY",
    "STAGE_ORDER",
    "classify_move",
    "is_stage",
    "next_stage",
    "previous_stage",
    "stage_rank",
    "stages_between",
]
