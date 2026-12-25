"""Recompute a project's persisted GPU network graph projection."""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from backend.core.network.projections.contracts import NETWORK_GRAPH_LAYOUT_ALGORITHM
from backend.core.network.projections.materialization import (
    materialize_committed_network_graph_projection,
)
from backend.core.network.projections.signature import network_graph_signature
from backend.core.network.projections.store import load_network_graph_projection
from backend.models.access.users import User  # noqa: F401
from backend.models.assets.materializations import AssetMaterialization  # noqa: F401
from backend.models.knowledge.entities import Entity, EntityRelationship  # noqa: F401
from backend.models.knowledge.ontology_projections import OntologyProjectionRun  # noqa: F401
from backend.models.pipelines.pipeline_runs import PipelineRun  # noqa: F401
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.scripts.ontology.ontology_cli_db import (
    connection_capacity_error_payload,
    create_ontology_cli_engine,
)


def recompute_project_network_projection(
    session: Session,
    *,
    project_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Refresh one project's projection rows and return freshness metadata."""

    project = _resolve_project(session, project_id)
    if project is None:
        return {"project": None, "error": "no project with active entities found"}

    current_signature = network_graph_signature(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    previous_projection = load_network_graph_projection(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    previous_status = _projection_status(
        previous_projection,
        current_signature=current_signature,
    )
    previous_payload = _projection_payload(
        previous_projection,
        current_signature=current_signature,
        status=previous_status,
    )
    started = time.perf_counter()
    projection = materialize_committed_network_graph_projection(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    verified_signature = network_graph_signature(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    status = _projection_status(projection, current_signature=verified_signature)
    return {
        "status": status,
        "duration_sec": round(time.perf_counter() - started, 3),
        "project": {
            "id": str(project.id),
            "tenant_id": str(project.tenant_id) if project.tenant_id else None,
            "name": project.name,
        },
        "previous_projection": previous_payload,
        "projection": _projection_payload(
            projection,
            current_signature=verified_signature,
            status=status,
        ),
    }


def _resolve_project(session: Session, project_id: uuid.UUID | None) -> Project | None:
    if project_id is not None:
        return session.get(Project, project_id)
    row = session.execute(
        text(
            """
            SELECT project_id
            FROM entities
            WHERE archived_at IS NULL
            GROUP BY project_id
            ORDER BY count(*) DESC, project_id ASC
            LIMIT 1
            """
        )
    ).one_or_none()
    return session.get(Project, row[0]) if row is not None else None


def _projection_status(
    projection: NetworkGraphProjection | None,
    *,
    current_signature: str,
) -> str:
    if projection is None:
        return "missing"
    if (
        projection.graph_signature == current_signature
        and projection.layout_algorithm == NETWORK_GRAPH_LAYOUT_ALGORITHM
    ):
        return "fresh"
    return "stale"


def _projection_payload(
    projection: NetworkGraphProjection | None,
    *,
    current_signature: str,
    status: str,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "status": status,
        "current_signature": current_signature,
    }
    if projection is None:
        return payload
    payload.update(
        {
            "id": str(projection.id),
            "signature": projection.graph_signature,
            "layout_algorithm": projection.layout_algorithm,
            "expected_layout_algorithm": NETWORK_GRAPH_LAYOUT_ALGORITHM,
            "node_count": projection.node_count,
            "edge_count": projection.edge_count,
            "community_count": projection.community_count,
            "metadata_json": projection.metadata_json or {},
            "updated_at": projection.updated_at,
        }
    )
    return payload


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_ontology_cli_engine()
    try:
        with Session(engine) as session:
            session.execute(
                text(f"SET statement_timeout = {max(0, int(args.statement_timeout_ms))}")
            )
            payload = recompute_project_network_projection(
                session,
                project_id=args.project_id,
            )
    except OperationalError as exc:
        capacity_payload = connection_capacity_error_payload(exc)
        if capacity_payload is None:
            raise
        payload = capacity_payload
    print(json.dumps(payload, default=_json_default, indent=None if args.json else 2))
    return 0 if payload.get("status") == "fresh" else 2


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, default=None)
    parser.add_argument("--statement-timeout-ms", type=int, default=3_600_000)
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


def _json_default(value: Any) -> str | None:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return None


if __name__ == "__main__":
    raise SystemExit(main())
