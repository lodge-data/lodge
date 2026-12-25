"""Platform status, external integrations, publications, and internal service routers."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.exports.archive import router as archive_router
from backend.api.foundry_web_corpus import router as foundry_web_corpus_router
from backend.api.integrations.datacite import router as datacite_router
from backend.api.integrations.dmp import router as dmp_router
from backend.api.managed_pipelines.app_runs import router as app_pipeline_runs_router
from backend.api.managed_pipelines.external_triggers import public_router as external_trigger_router
from backend.api.mcp.instructions_http import router as agent_instructions_router
from backend.api.mcp.routes import router as mcp_router
from backend.api.media import router as media_router
from backend.api.oai_pmh import router as oai_pmh_router
from backend.api.oauth.routes import router as oauth_router
from backend.api.objects import router as objects_router
from backend.api.platform.manifest import router as manifest_router
from backend.api.platform.status import router as status_router
from backend.api.publications.router import router as publications_router
from backend.api.realtime import internal_router as internal_realtime_router
from backend.api.reports import router as reports_router


def routers() -> tuple[APIRouter, ...]:
    return (
        status_router,
        reports_router,
        dmp_router,
        archive_router,
        publications_router,
        oai_pmh_router,
        datacite_router,
        foundry_web_corpus_router,
        internal_realtime_router,
        objects_router,
        media_router,
        manifest_router,
        external_trigger_router,
        app_pipeline_runs_router,
        oauth_router,
        mcp_router,
        agent_instructions_router,
    )
