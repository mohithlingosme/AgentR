"""The API routers, mounted under ``/api/v1`` by :func:`legalresearch.api.app.create_app`.

One module per workspace area, in the order a researcher meets them. Import order is the
mount order, which is also the order OpenAPI lists tags in.
"""
from __future__ import annotations

from legalresearch.api.routes.analysis import router as analysis_router
from legalresearch.api.routes.approvals import router as approvals_router
from legalresearch.api.routes.cfp import router as cfp_router
from legalresearch.api.routes.costs import router as costs_router
from legalresearch.api.routes.evidence import router as evidence_router
from legalresearch.api.routes.flow import router as flow_router
from legalresearch.api.routes.jobs import router as jobs_router
from legalresearch.api.routes.journals import router as journals_router
from legalresearch.api.routes.legal import router as legal_router
from legalresearch.api.routes.library import router as library_router
from legalresearch.api.routes.manuscript import router as manuscript_router
from legalresearch.api.routes.ops import router as ops_router
from legalresearch.api.routes.originality import router as originality_router
from legalresearch.api.routes.planning import router as planning_router
from legalresearch.api.routes.pipeline import router as pipeline_router
from legalresearch.api.routes.profile import router as profile_router
from legalresearch.api.routes.projects import router as projects_router
from legalresearch.api.routes.questions import router as questions_router
from legalresearch.api.routes.system import router as system_router

#: Mounted by ``create_app`` in this order.
ALL_ROUTERS = (
    system_router,
    profile_router,
    projects_router,
    planning_router,
    questions_router,
    pipeline_router,
    flow_router,
    jobs_router,
    ops_router,
    approvals_router,
    library_router,
    legal_router,
    evidence_router,
    analysis_router,
    originality_router,
    manuscript_router,
    journals_router,
    costs_router,
    cfp_router,
)

__all__ = ["ALL_ROUTERS"]
