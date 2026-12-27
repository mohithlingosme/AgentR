"""Error mapping shared by the product-spine growth routes.

Services raise typed exceptions; this turns them into the platform's one refusal envelope
(``{error: {code, message, ...}}``) and rolls the request session back so a refused call never
commits a partial write.
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.legal.asof import HumanVerificationRequired, LegalSnapshotError
from legalresearch.manuscript.publication import ApprovalRequired, PublicationError
from legalresearch.opportunities.service import HumanRequired, IntakeError
from legalresearch.portfolio.service import PortfolioError, VerificationRefused
from legalresearch.qualification.service import DecisionRefused
from legalresearch.research_control.service import ControlError, ControlRefused
from legalresearch.research_tools.registry import ToolMethodUnsupported
from legalresearch.source_access.sarrie import RightsRefused
from legalresearch.source_access.service import AccessError

_HUMAN = (
    HumanRequired, DecisionRefused, ControlRefused, ApprovalRequired,
    HumanVerificationRequired, VerificationRefused,
)
_INVALID = (
    IntakeError, AccessError, ControlError, LegalSnapshotError, PublicationError,
    PortfolioError,
)


def refusal(exc: Exception, request: Request | None, session: Session | None) -> JSONResponse:
    if isinstance(exc, HTTPException):
        raise exc
    if isinstance(exc, RightsRefused):
        if session is not None:
            session.rollback()
        return deps.refuse(
            403, "rights_refused", str(exc), request=request,
            action=exc.action, dimension=exc.dimension, state=exc.state,
        )
    if isinstance(exc, _HUMAN):
        if session is not None:
            session.rollback()
        return deps.refuse(403, "human_actor_required", str(exc), request=request)
    if isinstance(exc, ToolMethodUnsupported):
        if session is not None:
            session.rollback()
        return deps.refuse(409, "method_unsupported", str(exc), request=request)
    if isinstance(exc, _INVALID) or isinstance(exc, ValueError):
        if session is not None:
            session.rollback()
        return deps.refuse(400, "invalid_request", str(exc), request=request)
    raise exc


def not_found(label: str, ident: Any = None) -> Any:
    suffix = f" {ident!r}" if ident is not None else ""
    raise HTTPException(status_code=404, detail=f"no {label}{suffix}")
