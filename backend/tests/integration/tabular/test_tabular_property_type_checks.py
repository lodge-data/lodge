"""A mapping load writes entity properties under the declared types, like an API write.

A cell the property's type cannot hold (``"Yes"`` for a boolean) fails its row
with a message naming the property, the column, and the value; a cell it can
hold is stored normalized (``"true"`` and ``True`` both become ``True``).
"""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403

ROWS = [
    {"account_id": "a", "account_name": "Text true", "active": "true"},
    {"account_id": "b", "account_name": "Text yes", "active": "Yes"},
    {"account_id": "c", "account_name": "Native true", "active": True},
    {"account_id": "d", "account_name": "Text false", "active": "false"},
]


def _materialize(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    *,
    declared: list[dict[str, Any]],
    mapped_type: str,
) -> TabularOntologyMaterializationRun:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="account",
            display_name="Account",
            properties=declared,
        )
    )
    db_session.commit()
    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name", "active"),
        pk_columns=["account_id"],
        row_count=len(ROWS),
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
        property_mappings=[{"column": "active", "property": "active", "type": mapped_type}],
    )
    _patch_rows(monkeypatch, {table.id: ROWS})
    return materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )


def _assert_only_the_yes_row_failed(
    db_session: Session, project: Project, run: TabularOntologyMaterializationRun
) -> None:
    assert run.status == "completed_with_errors", run.failures
    failures = run.failures or []
    assert len(failures) == 1, failures
    error = str(failures[0].get("error") or "")
    assert "'active'" in error and "Column 'active'" in error and '"Yes"' in error
    assert "boolean" in error
    db_session.expire_all()
    active = {
        entity.canonical_name: entity.properties.get("active")
        for entity in _entities(db_session, project)
    }
    assert active == {"Native true": True, "Text false": False, "Text true": True}
    assert all(type(value) is bool for value in active.values())


def test_a_cell_the_declared_boolean_cannot_hold_fails_its_row(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _materialize(
        db_session,
        project,
        monkeypatch,
        # The entity type's declaration wins over the type the mapping names.
        declared=[{"name": "active", "type": "boolean", "temporal": False}],
        mapped_type="string",
    )

    _assert_only_the_yes_row_failed(db_session, project, run)


def test_a_cell_the_mapped_boolean_cannot_hold_fails_its_row(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _materialize(db_session, project, monkeypatch, declared=[], mapped_type="boolean")

    _assert_only_the_yes_row_failed(db_session, project, run)
