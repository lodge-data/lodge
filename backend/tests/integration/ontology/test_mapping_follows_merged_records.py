"""A mapping keeps applying its table after two of its records were merged.

A merge archives the merged-away record and keeps the row that produced it. The
next refresh still finds that record by the row's identity; what the row says
belongs on the survivor.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.models.projects.projects import Project
from backend.modules.ontology.observations import mapping_bindings
from backend.modules.ontology.observations.mapping_bindings import find_entities_for_rows
from backend.modules.ontology.observations.positional import apply_observation_rows
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import _mapping
from backend.tests.support.merged_entities import merge_into

pytestmark = pytest.mark.integration

_START = datetime(2026, 11, 8, tzinfo=timezone.utc)


def _rows(survivor: str, duplicate: str, *, day: int) -> pd.DataFrame:
    observed = (_START + timedelta(days=day)).isoformat()
    return pd.DataFrame(
        [
            {"athlete_key": "Kept", "lifecycle": survivor, "observed_at": _START.isoformat()},
            {"athlete_key": "Duplicate", "lifecycle": duplicate, "observed_at": observed},
        ]
    )


class _Table:
    """An athlete table whose mapping reads each athlete's lifecycle state."""

    def __init__(self, session: Session, project: Project) -> None:
        self.session, self.project = session, project
        session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="athlete",
                display_name="Athlete",
                properties=[],
                operational_config={
                    "enabled": True,
                    "initial_state": "active",
                    "states": [{"name": "active"}, {"name": "departed"}],
                },
            )
        )
        session.commit()
        self.table = ingest(session, project, _rows("active", "active", day=0), "athletes")
        self.mapping = _mapping(
            session,
            self.table,
            entity_type="athlete",
            identity_columns=["athlete_key"],
            name_column="athlete_key",
            property_mappings=[{"column": "lifecycle", "property": "lifecycle", "type": "string"}],
        )
        self.mapping.mapping_config = {
            **self.mapping.mapping_config,
            "observation_bindings": {
                "state": {
                    "value_column": "lifecycle",
                    "observed_at_column": "observed_at",
                    "value_to_state": {"active": "active", "departed": "departed"},
                }
            },
        }
        session.add(self.mapping)
        session.commit()

    def apply(self, frame: pd.DataFrame) -> int:
        result = apply_observation_rows(
            self.session,
            project=self.project,
            datatable=self.table,
            mapping=self.mapping,
            frame=frame,
            materialization_source="test:athletes",
            projection_trigger_kind="pipeline_apply_mapping",
            actor_id=self.project.owner_id,
            relationships=False,
        )
        self.session.commit()
        return result.state_observation_count

    def found(self) -> list[Entity | None]:
        return find_entities_for_rows(
            self.session,
            mapping=self.mapping,
            datatable=self.table,
            config=dict(self.mapping.mapping_config),
            rows=[{"athlete_key": "Kept"}, {"athlete_key": "Duplicate"}],
        )

    def entity(self, name: str) -> Entity:
        return self.session.exec(
            select(Entity)
            .where(col(Entity.project_id) == self.project.id)
            .where(col(Entity.canonical_name) == name)
        ).one()

    def state(self, entity: Entity) -> str:
        return self.session.exec(
            select(OntologyObjectState.state).where(
                col(OntologyObjectState.entity_id) == entity.id
            )
        ).one()


@pytest.fixture
def athletes(db_session: Session, project: Project) -> _Table:
    table = _Table(db_session, project)
    assert table.apply(_rows("active", "active", day=0)) == 2
    return table


def test_a_refresh_after_a_merge_updates_the_survivor(athletes: _Table) -> None:
    kept, duplicate = athletes.entity("Kept"), athletes.entity("Duplicate")
    merge_into(athletes.session, athletes.project, kept, duplicate)

    assert [row.id for row in athletes.found() if row] == [kept.id, kept.id]
    # Both rows now describe one athlete; the later one decides its state.
    assert athletes.apply(_rows("active", "departed", day=1)) == 1
    assert athletes.state(kept) == "departed"


def test_a_restricted_duplicate_keeps_its_own_facts(
    athletes: _Table, monkeypatch: pytest.MonkeyPatch
) -> None:
    kept, duplicate = athletes.entity("Kept"), athletes.entity("Duplicate")
    merge_into(athletes.session, athletes.project, kept, duplicate)
    # What fold_targets answers for a member with a record requirement of its own.
    monkeypatch.setattr(
        mapping_bindings,
        "fold_targets",
        lambda _session, *, survivors, **_: {i: i for i in survivors},
    )
    assert [row.id for row in athletes.found() if row] == [kept.id, duplicate.id]


def test_a_removed_record_is_still_reported(athletes: _Table) -> None:
    duplicate = athletes.entity("Duplicate")
    athletes.session.execute(
        text("UPDATE entities SET archived_at=:now WHERE id=:id"),
        {"now": utcnow(), "id": duplicate.id},
    )
    athletes.session.commit()
    kept, removed = athletes.found()
    assert kept is not None and removed is None
    with pytest.raises(RuntimeError, match="1 of 2 rows"):
        mapping_bindings._entities_for_rows(
            athletes.session,
            mapping=athletes.mapping,
            datatable=athletes.table,
            config=dict(athletes.mapping.mapping_config),
            rows=[{"athlete_key": "Kept"}, {"athlete_key": "Duplicate"}],
        )
