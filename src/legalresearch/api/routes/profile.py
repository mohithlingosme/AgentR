"""The saved researcher profile: read it once, edit it whenever the interests change.

Two routes, no gate. The profile is the researcher's own statement of what they work on; it is
not an approval, not evidence, and not a credential store. The write records the actor that
supplied it so a later reader can see whose interests these are.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.services import profile as profile_service

router = APIRouter(tags=["profile"])


class ProfileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, max_length=128)
    affiliation: str | None = Field(default=None, max_length=256)
    orcid: str | None = Field(default=None, max_length=32)
    interests: list[str] | None = None
    disciplines: list[str] | None = None
    legal_subjects: list[str] | None = None
    jurisdictions: list[str] | None = None
    technology_interests: list[str] | None = None
    financial_interests: list[str] | None = None
    methodologies: list[str] | None = None
    publication_preferences: dict[str, Any] | None = None
    weekly_hours: float | None = Field(default=None, ge=0, le=168)
    budget_inr: float | None = Field(default=None, ge=0)
    actor: str = Field(default="", max_length=120)


@router.get("/profile", summary="The saved researcher profile")
def read_profile(session: Session = Depends(deps.db_session)) -> dict:
    return profile_service.view(session)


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
    out["note"] = ("the profile records what you stated. Topic discovery may use those interests "
                   "as subjects to investigate; nothing here asserts that a topic is original.")
    return out
