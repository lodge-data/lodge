"""An operator's pause of automatic runs outlives an edit to the mapping.

Editing a mapping approves a new version that supersedes the paused one. If the
new version started unpaused, fixing a typo would silently turn automatic
re-runs back on for a mapping the operator stopped on purpose.
"""

# ruff: noqa: F403,F405
from __future__ import annotations

from backend.modules.ontology.tabular_mapping.refresh_pause import (
    set_automatic_refresh_paused,
)
from backend.modules.ontology.tabular_mapping.service import create_manual_tabular_mapping
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]

_ROW = {"vendor_id": "v1", "vendor_name": "Acme", "legal_name": "Acme Inc", "service": "steel"}


def _config(name_column: str) -> dict:
    return {
        "entity_type": "vendor",
        "identity_columns": ["vendor_id"],
        "aggregation": "row_per_entity",
        "name_column": name_column,
        "property_mappings": [{"column": "service", "property": "service", "type": "string"}],
    }


def _approve(session: Session, project: Project, table, name_column: str):
    mapping = create_manual_tabular_mapping(
        session,
        datatable=table,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        mapping_config=_config(name_column),
        title="vendors",
        proposed_by="test",
    )
    session.commit()
    return mapping


def _vendors(session: Session, project: Project):
    _seed_ontology(
        session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["vendor"]
    )
    return _datatable(
        session,
        project,
        name="Vendors",
        columns=[
            {"name": "vendor_id", "type": "TEXT"},
            {"name": "vendor_name", "type": "TEXT"},
            {"name": "legal_name", "type": "TEXT"},
            {"name": "service", "type": "TEXT"},
        ],
        pk_columns=["vendor_id"],
        row_count=1,
    )


def test_a_new_version_of_a_paused_mapping_starts_paused(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    table = _vendors(db_session, project)
    _patch_rows(monkeypatch, {table.id: [_ROW]})
    first = _approve(db_session, project, table, "vendor_name")
    paused = set_automatic_refresh_paused(
        db_session,
        mapping=first,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        paused=True,
    )
    db_session.commit()

    second = _approve(db_session, project, table, "legal_name")

    db_session.refresh(first)
    assert first.status == "superseded"
    assert second.status == "active"
    assert second.version == first.version + 1
    assert second.automatic_refresh_paused_at == paused.automatic_refresh_paused_at
    assert second.automatic_refresh_paused_by == project.owner_id


def test_a_new_version_of_an_unpaused_mapping_starts_unpaused(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    table = _vendors(db_session, project)
    _patch_rows(monkeypatch, {table.id: [_ROW]})
    first = _approve(db_session, project, table, "vendor_name")

    second = _approve(db_session, project, table, "legal_name")

    db_session.refresh(first)
    assert first.status == "superseded"
    assert second.automatic_refresh_paused_at is None
    assert second.automatic_refresh_paused_by is None
