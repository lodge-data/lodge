"""Rendered-name dependencies agree in row and bulk provenance writers."""

from __future__ import annotations

import pytest
from sqlalchemy import text

import backend.modules.ontology.tabular_mapping.materialization.scale_policy as scale_policy
from backend.modules.ontology.tabular_mapping import materialize_tabular_ontology_mapping
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _datatable,
    _mapping,
    _patch_rows,
    _seed_entity_type,
)


@pytest.mark.parametrize("bulk", [False, True])
@pytest.mark.parametrize("template", [None, "{first}{last}", "Record {first}"])
def test_rendered_name_records_actual_source_columns(
    db_session, project, monkeypatch, bulk, template
):
    _seed_entity_type(db_session, project, "account")
    rows = [
        {"account_id": "a", "account_name": "Direct ", "first": None, "last": None},
        {"account_id": "b", "account_name": None, "first": None, "last": None},
        {"account_id": "c", "account_name": "", "first": "", "last": "\u00a0\t\n"},
        {"account_id": "d", "account_name": "Backup", "first": "A", "last": "B"},
        {"account_id": "e", "account_name": " ", "first": None, "last": None},
    ]
    table = _datatable(
        db_session,
        project,
        name="Name evidence",
        row_count=len(rows),
        columns=_columns("account_id", "account_name", "first", "last", "region", "tier"),
        pk_columns=["account_id"],
    )
    mapping = _mapping(db_session, table, property_provenance_mode="property")
    if template is not None:
        mapping.mapping_config = {**mapping.mapping_config, "name_template": template}
        db_session.add(mapping)
        db_session.commit()
    _patch_rows(monkeypatch, {table.id: rows})
    monkeypatch.setattr(scale_policy, "LARGE_MATERIALIZATION_ROWS", 2 if bulk else 100_000)
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    assert run.status == "completed"
    observed = {
        row.account_id: (row.canonical_name, row.source_columns)
        for row in db_session.execute(
            text("""
            SELECT c.identity_values->>'account_id' AS account_id,
                   e.canonical_name, p.source_columns
            FROM ontology_property_provenance p
            JOIN entity_tabular_contributions c ON c.id=p.entity_tabular_contribution_id
            JOIN entities e ON e.id=p.entity_id
            WHERE p.mapping_id=:mapping AND p.property_name='canonical_name'
        """),
            {"mapping": mapping.id},
        )
    }
    if template == "Record {first}":
        expected = {
            row["account_id"]: ("Record A" if row["account_id"] == "d" else "Record", ["first"])
            for row in rows
        }
    else:
        expected = {
            "a": ("Direct ", ["account_name"]),
            "b": ("b", ["account_id"]),
            "c": ("c", ["account_id"]),
            "e": (" ", ["account_name"]),
            "d": ("AB", ["first", "last"]) if template else ("Backup", ["account_name"]),
        }
    assert observed == expected

    # Repair previously stamped configured-column evidence, then verify stable evidence identity.
    if template is None:
        key = db_session.execute(
            text("""
            SELECT p.id FROM ontology_property_provenance p
            JOIN entity_tabular_contributions c ON c.id=p.entity_tabular_contribution_id
            WHERE p.mapping_id=:mapping AND p.property_name='canonical_name'
              AND c.identity_values->>'account_id'='b'
        """),
            {"mapping": mapping.id},
        ).scalar_one()
        db_session.execute(
            text("""
            UPDATE ontology_property_provenance SET source_columns='["account_name"]'::jsonb
            WHERE id=:id
        """),
            {"id": key},
        )
        db_session.commit()
        for _ in range(2):
            repaired = materialize_tabular_ontology_mapping(
                db_session,
                mapping=mapping,
                datatable=table,
                tenant_id=project.tenant_id,
                actor_id=project.owner_id,
            )
            db_session.commit()
            assert repaired.status == "completed"
            assert db_session.execute(
                text("""
                SELECT source_columns FROM ontology_property_provenance WHERE id=:id
            """),
                {"id": key},
            ).scalar_one() == ["account_id"]
