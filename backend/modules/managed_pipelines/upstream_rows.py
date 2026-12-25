"""Canonical reader for rows emitted by upstream pipeline nodes.

Row-consuming nodes (geocode,
web_enrich) read their input rows from the upstream node's
``output_assets``. Upstream producers emit rows two ways:

- inline ``rows`` lists (ontology_query bundles, agent-task row bundles), and
- materialized DataTable references (``asset_kind: datatable`` +
  ``asset_id``), which is how every function output looks - the
  manifest validator strips inline rows once the table is materialized.

Consumers must hydrate the second shape or a workflow that passes its
sandbox verification silently produces zero rows on its first live run
(the node "skips" with no incoming rows). Hydration failures raise -
rows are never silently dropped.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, Optional

from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.runtime.snapshot_access import requires_snapshot
from backend.modules.managed_pipelines.typed_io import UPSTREAM_KEY

if TYPE_CHECKING:
    from backend.models.pipelines.runs import ManagedPipelineRunNode
    from backend.modules.managed_pipelines.graph.execution import ExecutionNode

logger = logging.getLogger(__name__)


def _upstream_assets(
    definition_node: "ExecutionNode",
    run_nodes: dict[str, "ManagedPipelineRunNode"],
) -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield ``(upstream_node_key, asset)`` for every upstream output asset."""

    upstream_key = definition_node.config.get(UPSTREAM_KEY)
    keys = (
        [str(upstream_key)]
        if upstream_key
        else [
            str(dep.get("node_key"))
            for dep in definition_node.dependencies or []
            if dep.get("node_key")
        ]
    )
    for key in keys:
        upstream = run_nodes.get(key)
        if upstream is None:
            continue
        for asset in upstream.output_assets or []:
            if isinstance(asset, dict):
                yield key, asset


def upstream_output_rows(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    definition_node: "ExecutionNode",
    run_nodes: dict[str, "ManagedPipelineRunNode"],
    roles: Optional[set[str]] = None,
) -> list[dict[str, Any]]:
    """Every row the configured (or dependency) upstream nodes emitted.

    ``roles`` filters to named outputs; ``None`` accepts every output.
    Inline row bundles are read directly; materialized datatable outputs
    are hydrated in full through the tiered table reader (bounded by what
    the upstream node chose to emit - a consumer must see every row the
    producer produced, so there is no cap here).
    """

    rows: list[dict[str, Any]] = []
    hydration_cache: dict[str, list[dict[str, Any]]] = {}
    for key, asset in _upstream_assets(definition_node, run_nodes):
        with _node_reader(session, run_nodes[key]) as reader:
            _require_snapshot(reader, run_nodes[key], asset)
            rows.extend(
                _asset_rows(
                    reader,
                    project_id=project_id,
                    tenant_id=tenant_id,
                    upstream_node_key=key,
                    asset=asset,
                    roles=roles,
                    hydration_cache=hydration_cache,
                )
            )
    return rows


def run_node_output_rows(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    upstream_node_key: str,
    run_node: Optional["ManagedPipelineRunNode"],
    hydration_cache: Optional[dict[str, list[dict[str, Any]]]] = None,
) -> list[dict[str, Any]]:
    """Every row one named run node emitted, across all its output roles.

    Serves consumers that address a specific upstream node rather than
    walking dependencies ($upstream config bindings). Same hydration
    contract as :func:`upstream_output_rows`; pass ``hydration_cache``
    (a dict the caller keeps) to share datatable reads across calls.
    """

    if run_node is None:
        return []
    cache = hydration_cache if hydration_cache is not None else {}
    rows: list[dict[str, Any]] = []
    for asset in run_node.output_assets or []:
        if not isinstance(asset, dict):
            continue
        with _node_reader(session, run_node) as reader:
            _require_snapshot(reader, run_node, asset)
            rows.extend(
                _asset_rows(
                    reader,
                    project_id=project_id,
                    tenant_id=tenant_id,
                    upstream_node_key=upstream_node_key,
                    asset=asset,
                    roles=None,
                    hydration_cache=cache,
                )
            )
    return rows


def _asset_rows(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    upstream_node_key: str,
    asset: dict[str, Any],
    roles: Optional[set[str]],
    hydration_cache: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    role = str(asset.get("role") or "")
    # Unnamed (empty-role) assets bypass the filter deliberately - this
    # preserves the pre-hydration reader's semantics. Real producers
    # always name their outputs (the manifest validator defaults to
    # "function_output"), so this only matters for legacy bundles.
    if roles is not None and role and role not in roles:
        return []
    asset_rows = asset.get("rows")
    if isinstance(asset_rows, list):
        return [row for row in asset_rows if isinstance(row, dict)]
    if asset.get("entity_id") or asset.get("operation_run_id"):
        # Ontology assets are their own row: propose emits one asset per
        # created operation run / entity.
        return [asset]
    if asset.get("asset_kind") == AssetKind.DATATABLE.value and asset.get("asset_id"):
        asset_id = str(asset.get("asset_id"))
        if asset_id not in hydration_cache:
            hydration_cache[asset_id] = _datatable_rows(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                asset_id=asset_id,
                upstream_node_key=upstream_node_key,
                role=role,
            )
        return hydration_cache[asset_id]
    return []


def upstream_output_roles(
    definition_node: "ExecutionNode",
    run_nodes: dict[str, "ManagedPipelineRunNode"],
) -> list[str]:
    """The distinct output roles the upstream nodes actually offered.

    Diagnostic companion to :func:`upstream_output_rows`: when a consumer
    matches zero rows, naming the roles that WERE available turns a dead
    "no incoming rows" skip into an actionable config fix.
    """

    roles: list[str] = []
    seen: set[str] = set()
    for _key, asset in _upstream_assets(definition_node, run_nodes):
        role = str(asset.get("role") or "")
        if role and role not in seen:
            seen.add(role)
            roles.append(role)
    return roles


def _datatable_rows(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    asset_id: str,
    upstream_node_key: str,
    role: str,
) -> list[dict[str, Any]]:
    from backend.core.auth.base import AuthUser
    from backend.core.middleware.principal_context import get_access_principal
    from backend.core.tables.access.selected_stream import open_governed_table_selection
    from backend.models.access.users import User

    label = f"upstream node {upstream_node_key!r} output {role or 'function_output'!r}"
    try:
        datatable_id = uuid.UUID(asset_id)
    except ValueError as exc:
        raise ManagedPipelineValidationError(f"{label} carries an invalid datatable id") from exc
    datatable = session.get(DataTable, datatable_id)
    if datatable is None or datatable.project_id != project_id:
        raise ManagedPipelineValidationError(f"{label} references a datatable outside the project")
    # Same tenant guard the sibling hydrators enforce
    # (function_inputs._datatable_input_payload,
    # stream_analytics_io._hydrate_asset_rows).
    if datatable.tenant_id is not None and datatable.tenant_id != tenant_id:
        raise ManagedPipelineValidationError(f"{label} references a datatable outside tenant scope")
    principal = get_access_principal()
    account = session.get(User, uuid.UUID(principal.principal_id)) if principal else None
    if account is None:
        raise ManagedPipelineValidationError("The table's current reader is unavailable")
    user = AuthUser(
        user_id=str(account.id),
        email=account.email,
        display_name=account.display_name,
        tenant_id=account.tenant_id,
        is_admin=account.is_admin,
    )
    rows = []
    try:
        with open_governed_table_selection(session, datatable, user, complete=True) as selection:
            for batch in selection:
                rows.extend(batch.values.to_pylist())
    except PermissionError as exc:
        raise ManagedPipelineValidationError(f"{label} datatable is not readable: {exc}") from exc
    logger.info(
        "hydrated %s rows from datatable %s for %s",
        len(rows),
        datatable_id,
        label,
    )
    return rows


def _require_snapshot(session: Session, run_node, asset: dict) -> None:
    if requires_snapshot(asset):
        from backend.modules.managed_pipelines.runtime.snapshot_access import (
            require_output_snapshot,
        )

        require_output_snapshot(session, run_node, asset, operation="read", as_run_actor=True)


@contextmanager
def _node_reader(session: Session, node):
    from backend.models.pipelines import ManagedPipelineRun
    from backend.models.projects.projects import Project
    from backend.modules.managed_pipelines.actor_access import actor_reader, run_actor

    project = session.get(Project, node.project_id)
    run = session.get(ManagedPipelineRun, node.run_id)
    if project is None or run is None:
        raise ManagedPipelineValidationError("The upstream pipeline output is unavailable")
    with actor_reader(session, project, run_actor(session, project, run)) as reader:
        yield reader
