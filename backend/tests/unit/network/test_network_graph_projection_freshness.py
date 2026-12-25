"""Freshness-query contracts for network graph closeout."""

from __future__ import annotations

from types import SimpleNamespace

import backend.core.network.projections.materialization as projection_materialization
from backend.core.network.projections.inputs_watermark import INPUTS_AS_OF_KEY


def test_incremental_refresh_uses_precomputed_structural_signature(monkeypatch) -> None:
    """A changed graph must not scan structural counters twice."""

    def fail_structural_signature(*_args, **_kwargs):
        raise AssertionError("the precomputed structural signature must be reused")

    monkeypatch.setattr(
        projection_materialization,
        "network_graph_structural_signature",
        fail_structural_signature,
    )
    projection = SimpleNamespace(
        graph_signature="previous",
        layout_algorithm=projection_materialization.NETWORK_GRAPH_LAYOUT_ALGORITHM,
        metadata_json={
            "structural_signature": "current",
            INPUTS_AS_OF_KEY: "2026-10-18T16:00:00+00:00",
        },
        project_id="project",
        tenant_id="tenant",
    )

    assert projection_materialization._is_incremental_refresh(
        object(),
        projection=projection,
        signature="changed",
        is_new=False,
        structural_signature="current",
    )


def test_unchanged_refresh_does_not_require_structural_signature(monkeypatch) -> None:
    """A fresh graph reuse path must not scan structural counter tables."""

    def fail_structural_signature(*_args, **_kwargs):
        raise AssertionError("unchanged graphs do not need structural counters")

    monkeypatch.setattr(
        projection_materialization,
        "network_graph_structural_signature",
        fail_structural_signature,
    )
    projection = SimpleNamespace(
        graph_signature="current",
        layout_algorithm=projection_materialization.NETWORK_GRAPH_LAYOUT_ALGORITHM,
        metadata_json={"structural_signature": "current"},
        project_id="project",
        tenant_id="tenant",
    )
    assert not projection_materialization._is_incremental_refresh(
        object(),
        projection=projection,
        signature="current",
        is_new=False,
        structural_signature=None,
    )
