"""Verified portfolio records and typed value estimates.

An item is only a ``VERIFIED_RECORD`` once a named human records the reference that verifies it.
Value estimates always carry a type; realised totals are ACTUAL + CONFIRMED only and pipeline
amounts are reported separately. Nothing here polls an external system.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.api.routes._growth import not_found, refusal
from legalresearch.db import models
from legalresearch.portfolio import service as portfolio

router = APIRouter(tags=["portfolio"])


class PortfolioBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    name: str = Field(min_length=1, max_length=160)
    description: str = ""
    owner: str = ""


class ItemBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    portfolio_id: int | None = None
    project_id: int | None = None
    item_type: str = "RESEARCH_RECORD"
    title: str = Field(min_length=1, max_length=500)
    metadata: dict[str, Any] = Field(default_factory=dict)
    notes: str = ""


class VerifyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    verification_ref: str = Field(min_length=1, max_length=512)


class ValueBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    portfolio_id: int | None = None
    portfolio_item_id: int | None = None
    opportunity_id: int | None = None
    label: str = ""
    amount_inr: float = Field(ge=0)
    estimate_type: str = "HYPOTHETICAL"
    basis: str = ""
    source_ref: str = ""
    confidence: str = "LOW"
    expected_date: str | None = None


@router.get("/portfolio", summary="Portfolios (the default verified-research portfolio is created on first read)")
def list_portfolios(session: Session = Depends(deps.db_session)) -> dict:
    portfolio.ensure_default_portfolio(session)
    rows = session.scalars(select(models.Portfolio).order_by(models.Portfolio.id)).all()
    return {"portfolios": [portfolio.portfolio_view(session, r) for r in rows], "count": len(rows),
            "item_types": list(portfolio.PORTFOLIO_ITEM_TYPES),
            "item_states": list(portfolio.PORTFOLIO_ITEM_STATES)}


@router.post("/portfolio", summary="Create a portfolio")
def create_portfolio(body: PortfolioBody, request: Request,
                     session: Session = Depends(deps.db_session)):
    actor, _ = deps.actor_identity(body.actor, request)
    try:
        row = portfolio.create_portfolio(session, body.model_dump(exclude={"actor"}), actor=actor)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return portfolio.portfolio_view(session, row)


@router.get("/portfolio/items", summary="Portfolio items")
def list_items(
    status: str | None = Query(default=None),
    session: Session = Depends(deps.db_session),
) -> dict:
    q = select(models.PortfolioItem).order_by(models.PortfolioItem.id.desc())
    if status:
        q = q.where(models.PortfolioItem.status == status.upper())
    rows = session.scalars(q).all()
    return {"items": [portfolio.item_view(r) for r in rows], "count": len(rows)}


@router.post("/portfolio/items", summary="Add an item to a portfolio (starts PENDING_VERIFICATION)")
def add_item(body: ItemBody, request: Request, session: Session = Depends(deps.db_session)):
    actor, _ = deps.actor_identity(body.actor, request)
    try:
        pid = body.portfolio_id
        if pid is None:
            pid = portfolio.ensure_default_portfolio(session, actor=actor).id
        payload = body.model_dump(exclude={"actor", "portfolio_id"})
        row = portfolio.add_item(session, pid, payload, actor=actor)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return {"item": portfolio.item_view(row)}


@router.get("/portfolio/items/{item_id}", summary="One portfolio item")
def get_item(item_id: int, session: Session = Depends(deps.db_session)) -> dict:
    row = session.get(models.PortfolioItem, item_id)
    if row is None:
        not_found("portfolio item", item_id)
    return portfolio.item_view(row)


@router.post("/portfolio/items/{item_id}/verify",
             summary="Human verification of a portfolio record (requires the verifying reference)")
def verify_item(item_id: int, body: VerifyBody, request: Request,
                session: Session = Depends(deps.db_session)):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    if session.get(models.PortfolioItem, item_id) is None:
        not_found("portfolio item", item_id)
    try:
        row = portfolio.verify_item(
            session, item_id, actor=actor, actor_kind=actor_kind,
            verification_ref=body.verification_ref)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return {"item": portfolio.item_view(row)}


@router.get("/portfolio/value-estimates", summary="Typed value estimates")
def list_values(
    portfolio_id: int | None = Query(default=None),
    session: Session = Depends(deps.db_session),
) -> dict:
    q = select(models.ValueEstimate).order_by(models.ValueEstimate.id.desc())
    if portfolio_id is not None:
        q = q.where(models.ValueEstimate.portfolio_id == portfolio_id)
    rows = session.scalars(q).all()
    return {"value_estimates": [portfolio.estimate_view(r) for r in rows], "count": len(rows),
            "estimate_types": list(portfolio.VALUE_ESTIMATE_TYPES)}


@router.post("/portfolio/value-estimates", summary="Record a typed value estimate")
def add_value(body: ValueBody, request: Request, session: Session = Depends(deps.db_session)):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    try:
        row = portfolio.add_value_estimate(session, body.model_dump(exclude={"actor"}),
                                           actor=actor, actor_kind=actor_kind)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return {"value_estimate": portfolio.estimate_view(row)}


@router.get("/portfolio/value-summary", summary="Value summary separated by estimate type")
def value_summary(
    portfolio_id: int | None = Query(default=None),
    session: Session = Depends(deps.db_session),
) -> dict:
    return portfolio.value_summary(session, portfolio_id)


@router.get("/portfolio/{portfolio_id}/monitoring",
            summary="Opt-in bounded monitoring summary (counts only, no external calls)")
def monitoring(portfolio_id: int, session: Session = Depends(deps.db_session)) -> dict:
    if session.get(models.Portfolio, portfolio_id) is None:
        not_found("portfolio", portfolio_id)
    return portfolio.monitoring_summary(session, portfolio_id)
