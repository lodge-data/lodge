"""Self-referential relationships survive a new mapping version.

A mapping whose relationship targets its own table (an episode that refreshes
an earlier episode) reuses the entities an earlier version materialized. The
new version's run sees those targets as already existing, so their
relationship contribution keys must be part of the window prefetch; before the
fix the run died with "relationship contribution key was neither prefetched
nor declared new".
"""

# ruff: noqa: F403,F405

from __future__ import annotations

import backend.modules.ontology.tabular_mapping as tabular_mapping
import backend.modules.ontology.tabular_mapping.materialization.core as materialization_core
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table


def _refresh_edges(db_session: Session, project: Project) -> list[tuple[str, str]]:
    """Every live edge, so a duplicate edge is visible rather than collapsed."""

    pairs: list[tuple[str, str]] = []
    for edge in db_session.scalars(
        select(EntityRelationship).where(
            col(EntityRelationship.project_id) == project.id,
            col(EntityRelationship.relationship_type) == "refreshes",
        )
    ):
        from_entity = db_session.get(Entity, edge.from_entity_id)
        to_entity = db_session.get(Entity, edge.to_entity_id)
        pairs.append((from_entity.canonical_name, to_entity.canonical_name))
    return sorted(pairs)


def _episode_mapping(
    db_session: Session,
    table: DataTable,
    *,
    aggregation: str,
    version: int,
) -> TabularOntologyMapping:
    mapping = _mapping(
        db_session,
        table,
        entity_type="decision_episode",
        identity_columns=["episode_id"],
        name_column="name",
        relationship_mappings=[
            {
                "relationship_type": "refreshes",
                "source_columns": ["refreshes"],
                "target_datatable_id": str(table.id),
                "target_identity_columns": ["episode_id"],
                "target_entity_type": "decision_episode",
            }
        ],
        version=version,
    )
    mapping.mapping_config = {**mapping.mapping_config, "aggregation": aggregation}
    db_session.add(mapping)
    db_session.commit()
    db_session.refresh(mapping)
    return mapping


@pytest.mark.parametrize("aggregation", ["aggregate_per_identity", "row_per_entity"])
@pytest.mark.parametrize("write_batch_size", [1, 1_000])
def test_new_mapping_version_rematerializes_self_referential_relationships(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    aggregation: str,
    write_batch_size: int,
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["decision_episode"],
        relationship_types=[("refreshes", "decision_episode", "decision_episode")],
    )
    table = _datatable(
        db_session,
        project,
        name="Decision Episodes",
        columns=_columns("episode_id", "name", "refreshes"),
        pk_columns=None,
        row_count=3,
    )
    rows_by_table: dict[uuid.UUID, list[dict[str, Any]]] = {
        table.id: [
            {"episode_id": "E1", "name": "Episode One", "refreshes": ""},
            {"episode_id": "E2", "name": "Episode Two", "refreshes": "E1"},
            {"episode_id": "E2", "name": "Episode Two", "refreshes": "E1"},
        ]
    }
    monkeypatch.setattr(
        tabular_mapping, "open_row_stream", fake_arrow_open_row_stream_by_table(rows_by_table)
    )
    monkeypatch.setattr(materialization_core, "DEFAULT_ROW_WRITE_BATCH_SIZE", write_batch_size)
    if aggregation == "row_per_entity":
        # Row-per-entity requires unique identities; drop the repeated row.
        rows_by_table[table.id] = rows_by_table[table.id][:2]
        table.row_count = 2
        db_session.add(table)
        db_session.commit()

    mapping_v1 = _episode_mapping(db_session, table, aggregation=aggregation, version=1)
    first = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping_v1,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    assert first.status == "completed", first.failures
    assert _refresh_edges(db_session, project) == [("Episode Two", "Episode One")]

    # The table is updated: a new episode refreshes an existing one, and an
    # existing episode now refreshes a different existing one (backward and
    # forward references both point at entities version 1 created).
    rows_by_table[table.id] = [
        {"episode_id": "E3", "name": "Episode Three", "refreshes": "E2"},
        {"episode_id": "E1", "name": "Episode One", "refreshes": "E2"},
        {"episode_id": "E2", "name": "Episode Two", "refreshes": "E1"},
    ]
    table.row_count = 3
    db_session.add(table)
    mapping_v1.status = "superseded"
    db_session.add(mapping_v1)
    db_session.commit()
    mapping_v2 = _episode_mapping(db_session, table, aggregation=aggregation, version=2)

    second = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping_v2,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert second.status == "completed", second.failures
    assert second.entity_count == 3
    assert _refresh_edges(db_session, project) == [
        ("Episode One", "Episode Two"),
        ("Episode Three", "Episode Two"),
        ("Episode Two", "Episode One"),
    ]
    names = [entity.canonical_name for entity in _entities(db_session, project)]
    assert names == ["Episode One", "Episode Three", "Episode Two"]
