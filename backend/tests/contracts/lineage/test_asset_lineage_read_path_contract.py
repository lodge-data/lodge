from __future__ import annotations

import inspect

import backend.main  # noqa: F401
from backend.api.asset_lineage import routes
from backend.models.assets.edges import AssetEdge


def _index(name: str):
    return next(index for index in AssetEdge.__table__.indexes if index.name == name)


def _columns(name: str) -> tuple[str, ...]:
    return tuple(column.name for column in _index(name).columns)


def _predicate(name: str) -> str | None:
    predicate = _index(name).dialect_options["postgresql"].get("where")
    return str(predicate) if predicate is not None else None


def test_asset_lineage_database_handlers_run_in_fastapi_worker_threads() -> None:
    handlers = (
        routes.get_asset_lineage,
        routes.get_asset_upstream_evidence,
        routes.get_asset_trace,
        routes.get_asset_provenance_scan,
        routes.get_asset_impact,
        routes.explain_asset_value,
        routes.get_asset_citations,
        routes.post_citation_correction,
        routes.get_asset_lineage_bundle,
    )

    assert all(not inspect.iscoroutinefunction(handler) for handler in handlers)


def test_asset_edge_indexes_cover_branch_scoped_traversal_and_citations() -> None:
    assert _columns("ix_asset_edges_tenant_branch_downstream_traversal") == (
        "tenant_id",
        "project_branch_id",
        "downstream_kind",
        "downstream_id",
        "upstream_kind",
        "upstream_id",
        "edge_type",
    )
    assert _columns("ix_asset_edges_nonproduces_upstream_recent") == (
        "tenant_id",
        "project_branch_id",
        "upstream_kind",
        "upstream_id",
        "edge_type",
        "created_at",
        "id",
    )
    assert _columns("ix_asset_edges_nonproduces_downstream_recent") == (
        "tenant_id",
        "project_branch_id",
        "downstream_kind",
        "downstream_id",
        "edge_type",
        "created_at",
        "id",
    )
    assert _predicate("ix_asset_edges_nonproduces_upstream_recent") == ("edge_type <> 'produces'")
    assert _predicate("ix_asset_edges_nonproduces_downstream_recent") == ("edge_type <> 'produces'")
