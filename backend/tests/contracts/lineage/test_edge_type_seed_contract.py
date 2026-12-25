"""Contract for migration-seeded lineage edge type vocabulary."""

from __future__ import annotations

import importlib

edge_type_seed = importlib.import_module(
    "backend.migrations.versions.0292_reseed_asset_edge_type_vocabulary"
)
edge_type_repair = importlib.import_module(
    "backend.migrations.versions.0375_restore_global_edge_type_vocabulary"
)
tenant_rebackfill = importlib.import_module(
    "backend.migrations.versions.0342_tenant_null_rebackfill"
)


def test_reseed_migration_contains_required_lineage_edge_types() -> None:
    categories = {name: category for _, name, _, _, category in edge_type_seed._EDGE_TYPES}

    assert categories == {
        "derived_from": "system",
        "publishes": "system",
        "edited_from": "system",
        "deidentified_from": "system",
        "produces": "system",
        "consumed_by": "system",
        "placed_on": "system",
        "agent_action": "system",
        "generated_from": "system",
        "cites": "citation",
        "quotes_from": "citation",
        "summarizes": "citation",
        "evidence_for": "citation",
        "contradicts": "citation",
        "inspired_by": "citation",
    }


def test_reseed_migration_uses_stable_unique_ids() -> None:
    ids = [row_id for row_id, *_ in edge_type_seed._EDGE_TYPES]

    assert len(ids) == len(set(ids))
    assert all(len(row_id) == 36 for row_id in ids)


def test_repair_migration_restores_the_complete_canonical_vocabulary() -> None:
    assert edge_type_repair._EDGE_TYPES == edge_type_seed._EDGE_TYPES


def test_tenant_backfill_preserves_global_edge_type_scope() -> None:
    assert (
        "asset_edge_type_definitions"
        in tenant_rebackfill._BACKFILL_EXCLUDED_TABLES
    )
