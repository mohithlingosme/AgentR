"""The API routers, mounted under ``/api/v1`` by :func:`legalresearch.api.app.create_app`.

One module per workspace area. The imports are alphabetical; :data:`ALL_ROUTERS` is the mount order,
which is also the order OpenAPI lists tags in -- the order a researcher meets them.
"""
from __future__ import annotations

from legalresearch.api.routes.analysis import router as analysis_router
from legalresearch.api.routes.approvals import router as approvals_router
from legalresearch.api.routes.cfp import router as cfp_router
from legalresearch.api.routes.costs import router as costs_router
from legalresearch.api.routes.evidence import router as evidence_router
from legalresearch.api.routes.environment import router as environment_router
from legalresearch.api.routes.flow import router as flow_router
from legalresearch.api.routes.intelligence import router as intelligence_router
from legalresearch.api.routes.jobs import router as jobs_router
from legalresearch.api.routes.journals import router as journals_router
from legalresearch.api.routes.legal import router as legal_router
from legalresearch.api.routes.legal_asof import router as legal_asof_router
from legalresearch.api.routes.library import router as library_router
from legalresearch.api.routes.manuscript import router as manuscript_router
from legalresearch.api.routes.opportunities import router as opportunities_router
from legalresearch.api.routes.ops import router as ops_router
from legalresearch.api.routes.originality import router as originality_router
from legalresearch.api.routes.planning import router as planning_router
from legalresearch.api.routes.pipeline import router as pipeline_router
from legalresearch.api.routes.portfolio import router as portfolio_router
from legalresearch.api.routes.profile import router as profile_router
from legalresearch.api.routes.profiles import router as profiles_router
from legalresearch.api.routes.projects import router as projects_router
from legalresearch.api.routes.publication import router as publication_router
from legalresearch.api.routes.questions import router as questions_router
from legalresearch.api.routes.research_control import router as research_control_router
from legalresearch.api.routes.research_tools import router as research_tools_router
from legalresearch.api.routes.source_access import router as source_access_router
from legalresearch.api.routes.system import router as system_router
from legalresearch.api.routes.tasks import router as tasks_router

#: Mounted by ``create_app`` in this order.
ALL_ROUTERS = (
    system_router,
    environment_router,
    profile_router,
    projects_router,
    planning_router,
    questions_router,
    pipeline_router,
    flow_router,
    tasks_router,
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
    intelligence_router,
    profiles_router,
    opportunities_router,
    source_access_router,
    research_tools_router,
    research_control_router,
    legal_asof_router,
    publication_router,
    portfolio_router,
)

__all__ = ["ALL_ROUTERS"]
