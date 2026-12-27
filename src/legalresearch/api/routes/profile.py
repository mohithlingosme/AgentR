"""The saved researcher profile: read it once, edit it whenever the interests change.

Two routes, no gate. The profile is the researcher's own statement of what they work on; it is
not an approval, not evidence, and not a credential store. The write records the actor that
supplied it so a later reader can see whose interests these are.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.services import profile as profile_service

router = APIRouter(tags=["profile"])


class ResearchAreaBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    weight: float = Field(default=5.0, ge=0, le=10)
    sub_interests: list[str] = Field(default_factory=list)


class ObjectiveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    priority: float = Field(default=0.0, ge=0, le=10)
    note: str | None = Field(default=None, max_length=200)


class ProfileObjectivesBody(BaseModel):
    """§5.1's five objective kinds, named rather than a free dict.

    A key outside the five is refused with its name instead of being dropped on the floor: an
    objective the researcher wrote and never saw again is worse than an error message. Each kind
    also accepts a bare number, which the service reads as the priority.
    """

    model_config = ConfigDict(extra="forbid")

    scholarship: ObjectiveBody | float | None = None
    professional_development: ObjectiveBody | float | None = None
    policy_impact: ObjectiveBody | float | None = None
    recognition: ObjectiveBody | float | None = None
    income: ObjectiveBody | float | None = None


class ProfileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, max_length=128)
    affiliation: str | None = Field(default=None, max_length=256)
    orcid: str | None = Field(default=None, max_length=32)
    interests: list[str] | None = None
    disciplines: list[str] | None = None
    legal_subjects: list[str] | None = None
    jurisdictions: list[str] | None = None
    primary_jurisdictions: list[str] | None = None
    comparator_jurisdictions: list[str] | None = None
    languages: list[str] | None = None
    skills: list[str] | None = None
    hardware_constraints: list[str] | None = None
    database_access: list[str] | None = None
    model_constraints: list[str] | None = None
    technology_interests: list[str] | None = None
    financial_interests: list[str] | None = None
    methodologies: list[str] | None = None
    research_areas: list[ResearchAreaBody] | None = None
    avoid_areas: list[str] | None = None
    objectives: ProfileObjectivesBody | None = None
    publication_preferences: dict[str, Any] | None = None
    weekly_hours: float | None = Field(default=None, ge=0, le=168)
    budget_inr: float | None = Field(default=None, ge=0)
    actor: str = Field(default="", max_length=120)


class ProfileRevertBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    actor: str = Field(default="", max_length=120)


class ProfileResetBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)


@router.get("/profile", summary="The saved researcher profile")
def read_profile(session: Session = Depends(deps.db_session)) -> dict:
    return profile_service.view(session)


@router.get("/profile/defaults", summary="The shipped default research profile")
def read_profile_defaults() -> dict:
    return profile_service.defaults()


@router.get("/profile/history", summary="Version history of the saved researcher profile")
def read_profile_history(
    session: Session = Depends(deps.db_session),
    limit: int = Query(default=20, ge=1, le=50),
) -> dict:
    return profile_service.history(session, limit=limit)


@router.post("/profile/revert", summary="Restore an earlier profile version as a new version")
def revert_profile(
    body: ProfileRevertBody,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.actor_identity(body.actor, request)
    try:
        out = profile_service.revert(session, body.version, actor=actor)
    except ValueError as exc:
        return deps.refuse(404, "profile_version_not_found", str(exc))
    out["status"] = "reverted"
    out["note"] = ("the snapshot recorded in the requested version was restored as a new version; "
                   "no history row was deleted")
    out["signer"] = {"actor": actor, "kind": actor_kind}
    return out


@router.post("/profile/reset", summary="Restore the shipped default profile as a new version")
def reset_profile(
    body: ProfileResetBody,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.actor_identity(body.actor, request)
    out = profile_service.reset_to_defaults(session, actor=actor)
    out["status"] = "reset"
    out["note"] = ("the shipped default priorities were written as a new version; the display "
                   "name, affiliation and ORCID were kept, the interest, jurisdiction, language, "
                   "objective and constraint lists were emptied, and no earlier history row was "
                   "deleted")
    out["signer"] = {"actor": actor, "kind": actor_kind}
    return out


@router.put("/profile", summary="Create or update the saved researcher profile")
def write_profile(
    body: ProfileBody,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, _ = deps.actor_identity(body.actor, request)
    payload = body.model_dump(exclude={"actor"}, exclude_none=True)
    out = profile_service.save(session, payload, actor=actor)
    out["status"] = "saved"
    out["note"] = ("the profile records what you stated. Research areas are weighted starting "
                   "priorities, not restrictions; topic discovery and venue matching read them "
                   "as your own statements and nothing here asserts that a topic is original. "
                   "Writing the primary/comparator jurisdiction split recomputes the flat "
                   "jurisdiction list as their union; the completeness block lists which profile "
                   "groups are still empty, which is a gap in what the system knows, not a "
                   "failure and not a gate.")
    return out
