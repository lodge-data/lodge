"""The foreign-target registry records branch facts written on Main rows.

Rows are written through SQLAlchemy Core with a generic value builder so every
covered table is exercised. Foreign keys to unrelated parents (mappings,
documents, runs) are not what these tests are about, so the session runs with
``session_replication_role = replica`` and the registry triggers are enabled
ALWAYS; CHECK and NOT NULL constraints still apply.
"""

from __future__ import annotations

import importlib.util
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session, SQLModel

from backend.migrations.foreign_target_triggers import ForeignTargetColumn, families
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.project_branches.foreign_target_triggers import (
    derived_foreign_target_columns,
    install_foreign_target_triggers,
    uncovered_tables,
    uninstall_foreign_target_triggers,
)
from backend.modules.project_branches.foreign_targets import (
    ForeignTarget,
    backfill_foreign_targets,
    foreign_targets,
)
from backend.tests.support.branch_row_helpers import insert_row
from backend.tests.support.owner_privileges import schema_owner

_VERSIONS = Path(__file__).resolve().parents[3] / "migrations" / "versions"
# Fact tables whose rows a branch can write on an untouched Main entity or
# relationship; the registry must cover every one (merge_layered_foreign).
_REQUIRED = {
    ("ontology_object_states", "entity_id"),
    ("entity_profiles", "entity_id"),
    ("entity_embeddings", "entity_id"),
    ("entity_identifier_claims", "entity_id"),
    ("ontology_entity_contributions", "canonical_entity_id"),
    ("entity_document_contributions", "entity_id"),
    ("entity_document_contributions", "relationship_id"),
    ("ontology_property_provenance", "entity_id"),
    ("ontology_property_provenance", "relationship_id"),
    ("ontology_relationship_contributions", "relationship_id"),
    ("ontology_property_values", "entity_id"),
    ("ontology_property_values", "relationship_id"),
    ("entity_geo_positions", "entity_id"),
    ("entity_tabular_contributions", "entity_id"),
    ("entity_tabular_contributions", "relationship_id"),
    ("entity_timeseries_property_refs", "entity_id"),
    ("entity_timeseries_observations", "entity_id"),
    ("tabular_relationship_assertions", "relationship_id"),
}


def _registry(session: Session, branch_id: uuid.UUID) -> set[tuple[str, str, uuid.UUID]]:
    return {
        (table, kind, target)
        for table, kind, target in session.execute(
            text(
                "SELECT table_name, target_kind, target_id FROM project_branch_foreign_targets "
                "WHERE branch_id = :b"
            ),
            {"b": branch_id},
        ).all()
    }


@pytest.fixture
def graph(db_session: Session, project: Project) -> dict[str, Any]:
    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
        db_session.execute(text("SET LOCAL session_replication_role = replica"))
        for family in families(derived_foreign_target_columns()):
            for trigger, _clause in family.triggers:
                db_session.execute(
                    text(f"ALTER TABLE {family.table} ENABLE ALWAYS TRIGGER {trigger}")
                )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="work",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    db_session.add(branch)
    db_session.flush()

    def entity(label: uuid.UUID | None) -> uuid.UUID:
        return insert_row(db_session, "entities", project, label)

    def relationship(label: uuid.UUID | None) -> uuid.UUID:
        return insert_row(
            db_session,
            "entity_relationships",
            project,
            label,
            from_entity_id=entity(label),
            to_entity_id=entity(label),
        )

    return {
        "project": project,
        "branch": branch,
        "new_owned": {"entity": entity, "relationship": relationship},
        "main": {"entity": entity(None), "relationship": relationship(None)},
        "main_2": {"entity": entity(None), "relationship": relationship(None)},
        "owned": {"entity": entity(branch.id), "relationship": relationship(branch.id)},
    }


def _fact(
    session: Session,
    graph: dict[str, Any],
    spec: ForeignTargetColumn,
    target: uuid.UUID,
    label: uuid.UUID | None,
) -> uuid.UUID:
    values: dict[str, Any] = {spec.column: target}
    for other in derived_foreign_target_columns():
        if other.table == spec.table and other.column != spec.column:
            table = SQLModel.metadata.tables[spec.table]
            values[other.column] = (
                None
                if table.c[other.column].nullable
                else graph["new_owned"][other.kind](graph["branch"].id)
            )
    if spec.table in ("ontology_property_values", "ontology_property_provenance"):
        values["target_kind"] = spec.kind
    return insert_row(session, spec.table, graph["project"], label, **values)


def _latest_migrated_columns() -> frozenset[ForeignTargetColumn]:
    """The snapshot of the newest migration that installs the registry triggers.

    Each such migration installs its full snapshot idempotently, so the newest
    one is what a migrated database carries.
    """

    snapshots = []
    for path in sorted(_VERSIONS.glob("*.py")):
        if "FOREIGN_TARGET_COLUMNS" not in path.read_text():
            continue
        spec = importlib.util.spec_from_file_location(path.stem, path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        snapshots.append((module.revision, frozenset(module.FOREIGN_TARGET_COLUMNS)))
    assert snapshots
    return max(snapshots)[1]


def test_migrations_install_every_covered_column() -> None:
    derived = derived_foreign_target_columns()
    assert _latest_migrated_columns() == set(derived), (
        "A fact table gained or lost a target column; add a migration with an "
        "updated FOREIGN_TARGET_COLUMNS that installs the triggers for it."
    )
    assert _REQUIRED <= {(column.table, column.column) for column in derived}


def test_uncovered_tables_compares_metadata_with_installed_triggers(db_session: Session) -> None:
    # The test schema has them installed, as production does; start without.
    with schema_owner(db_session):
        uninstall_foreign_target_triggers(db_session)
    expected = {column.table for column in derived_foreign_target_columns()}
    assert set(uncovered_tables(db_session)) == expected

    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)

    assert uncovered_tables(db_session) == {}


def test_branch_facts_on_main_targets_register_once_per_table(
    db_session: Session, graph: dict[str, Any]
) -> None:
    branch = graph["branch"]
    expected: set[tuple[str, str, uuid.UUID]] = set()
    for spec in derived_foreign_target_columns():
        main_target = graph["main"][spec.kind]
        _fact(db_session, graph, spec, main_target, branch.id)
        _fact(db_session, graph, spec, graph["owned"][spec.kind], branch.id)
        _fact(db_session, graph, spec, graph["main_2"][spec.kind], None)
        expected.add((spec.table, spec.kind, main_target))

    assert _registry(db_session, branch.id) == expected
    project_ids = db_session.execute(
        text("SELECT DISTINCT project_id FROM project_branch_foreign_targets")
    ).scalars()
    assert set(project_ids) == {graph["project"].id}


def test_a_statement_registers_each_target_once(db_session: Session, graph: dict[str, Any]) -> None:
    branch, project = graph["branch"], graph["project"]
    table = SQLModel.metadata.tables["ontology_property_values"]
    rows = [
        {
            "id": uuid.uuid4(),
            "tenant_id": project.tenant_id,
            "project_id": project.id,
            "project_branch_id": branch.id,
            "target_kind": "entity",
            "entity_id": target,
            "property_name": name,
            "raw_text": "v",
        }
        for target, name in (
            (graph["main"]["entity"], "a"),
            (graph["main"]["entity"], "b"),
            (graph["owned"]["entity"], "a"),
        )
    ]
    db_session.execute(table.insert(), rows)

    assert _registry(db_session, branch.id) == {
        ("ontology_property_values", "entity", graph["main"]["entity"])
    }


def test_update_of_target_or_label_registers_the_new_target(
    db_session: Session, graph: dict[str, Any]
) -> None:
    branch = graph["branch"]
    spec = ForeignTargetColumn("ontology_property_values", "entity_id", "entity")
    row = _fact(db_session, graph, spec, graph["owned"]["entity"], branch.id)
    main_row = _fact(db_session, graph, spec, graph["main_2"]["entity"], None)
    assert _registry(db_session, branch.id) == set()

    db_session.execute(
        text("UPDATE ontology_property_values SET entity_id = :t WHERE id = :id"),
        {"t": graph["main"]["entity"], "id": row},
    )
    db_session.execute(
        text("UPDATE ontology_property_values SET project_branch_id = :b WHERE id = :id"),
        {"b": branch.id, "id": main_row},
    )
    db_session.execute(
        text("UPDATE ontology_property_values SET raw_text = 'y', project_branch_id = NULL"),
    )

    assert _registry(db_session, branch.id) == {
        ("ontology_property_values", "entity", graph["main"]["entity"]),
        ("ontology_property_values", "entity", graph["main_2"]["entity"]),
    }


def test_backfill_reproduces_the_trigger_registry(
    db_session: Session, graph: dict[str, Any]
) -> None:
    branch = graph["branch"]
    for spec in derived_foreign_target_columns():
        _fact(db_session, graph, spec, graph["main"][spec.kind], branch.id)
        _fact(db_session, graph, spec, graph["main_2"][spec.kind], branch.id)
        _fact(db_session, graph, spec, graph["owned"][spec.kind], branch.id)
    from_triggers = _registry(db_session, branch.id)
    assert from_triggers
    db_session.execute(text("DELETE FROM project_branch_foreign_targets"))
    branch.foreign_targets_registered_at = None
    db_session.add(branch)
    db_session.flush()

    batches: list[int] = []
    marked: list[bool] = []
    added = backfill_foreign_targets(
        db_session,
        branch.id,
        batch_size=2,
        after_batch=lambda batch: (
            batches.append(batch.scanned),
            marked.append(branch.foreign_targets_registered_at is not None),
        ),
    )

    assert _registry(db_session, branch.id) == from_triggers
    # Only the last batch marks the branch registered.
    assert marked == [False] * (len(marked) - 1) + [True]
    assert added == len(from_triggers)
    assert len(batches) > 2  # paged, not one pass
    assert backfill_foreign_targets(db_session, branch.id, batch_size=2) == 0


def test_read_api_groups_by_table_and_can_confirm_live_facts(
    db_session: Session, graph: dict[str, Any]
) -> None:
    branch = graph["branch"]
    values = ForeignTargetColumn("ontology_property_values", "entity_id", "entity")
    claims = ForeignTargetColumn("entity_identifier_claims", "entity_id", "entity")
    gone = _fact(db_session, graph, values, graph["main"]["entity"], branch.id)
    _fact(db_session, graph, values, graph["main_2"]["entity"], branch.id)
    _fact(db_session, graph, claims, graph["main"]["entity"], branch.id)
    db_session.execute(text("DELETE FROM ontology_property_values WHERE id = :id"), {"id": gone})

    registered = foreign_targets(db_session, branch.id)
    live = foreign_targets(db_session, branch.id, live_only=True)

    both = sorted(ForeignTarget("entity", graph[key]["entity"]) for key in ("main", "main_2"))
    assert registered == {
        "entity_identifier_claims": [ForeignTarget("entity", graph["main"]["entity"])],
        "ontology_property_values": both,
    }
    assert live == {
        "entity_identifier_claims": [ForeignTarget("entity", graph["main"]["entity"])],
        "ontology_property_values": [ForeignTarget("entity", graph["main_2"]["entity"])],
    }
