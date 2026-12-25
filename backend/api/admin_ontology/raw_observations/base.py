"""Admin triage API for raw ontology observations (unbound types).

Open-vocabulary extraction parks every type/predicate surface it cannot bind
to the project's vocabulary as an ``ontology_raw_observations`` row, alongside
verbatim parse-failure payloads (``record_parse_failure`` /
``relation_parse_failure``). This module is the curation queue over that
table: a grouped read (one row per (observation_kind, normalized_name)), a
``bind`` action that resolves every row in a group to an existing canonical
type, and a ``dismiss`` action that resolves a group as noise.

It also exposes the Graph Curation page's tab-count badges
(``/curation-counts``) so the page loads all three counts with one cheap call.

Handlers are deliberately ``def`` (not ``async def``): they open sync DB
sessions, so FastAPI runs them on the threadpool instead of blocking the
event loop. The grouped read leans on the existing
``ix_ontology_raw_obs_project_kind_status`` index.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/ontology", tags=["admin", "ontology"])
