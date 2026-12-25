"""Every materialization write path is refused without authority and admitted with it.

Each case drives the real production function against the real governed tables
with the writer binding a claimed run installs, on native and Iceberg sources.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import psycopg2
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.runtime import Claimed
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
)
from backend.modules.ontology.projection.async_runs import (
    claim_materialization_run,
    enqueue_materialization_run,
)
from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
    MaterializationInputBinding,
    _installed_binding,
)
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    FieldValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
    RelatedValues,
    RelationshipStep,
)
from backend.tests.integration.access.test_access_grant_input_guard import _setup
from backend.tests.integration.tabular.test_governed_table_reader import World
from backend.tests.integration.tabular.test_materialization_input_writer import (
    _authority,
    _prepare,
    _sqlstate,
)
from backend.tests.integration.tabular.test_materialization_input_writer import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_materialization_input_writer import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_materialization_input_writer import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_materialization_input_writer import (
    remove_owned_lineage as remove_owned_lineage,
)
from backend.tests.integration.tabular.test_materialization_input_writer import world as world
from backend.tests.integration.tabular.test_table_row_rule_backfill import system


def _seed_people(w: World, count: int) -> list[uuid.UUID]:
    """Ordinary content that exists before any rule watches this project."""
    with Session(w.owner_engine) as session:
        people = [
            Entity(
                project_id=w.f.project,
                tenant_id=w.f.tenant,
                entity_type="person",
                canonical_name=f"Seed {index}",
                properties={"team_id": "seed"},
            )
            for index in range(count)
        ]
        session.add_all(people)
        session.commit()
        return [person.id for person in people]


def _claim(w: World, mapping_id: uuid.UUID) -> MaterializationInputBinding:
    """Enqueue and claim a real run, then bind exactly what the worker binds."""
    with Session(w.owner_engine) as session:
        run = enqueue_materialization_run(
            session,
            mapping=session.get(TabularOntologyMapping, mapping_id),
            datatable=session.get(DataTable, w.table_id),
            tenant_id=w.f.tenant,
            actor_id=uuid.UUID(w.f.principal.principal_id),
            include_inferred_relationships=False,
        )
        session.commit()
        assert isinstance(claim_materialization_run(session, run_id=run.id), Claimed)
        session.commit()
        session.refresh(run)
        return MaterializationInputBinding(
            run.id,
            run.project_id,
            run.tenant_id,
            run.project_branch_id,
            run.mapping_id,
            run.datatable_id,
            run.source_transaction_id,
            run.actor_id,
            run.lease_token,
            None,
        )


def _change_run(w: World, binding: MaterializationInputBinding, assignment: str) -> None:
    with w.owner_engine.begin() as connection:
        connection.execute(
            text(f"UPDATE tabular_ontology_materialization_runs SET {assignment} WHERE id=:id"),
            {"id": binding.run_id},
        )


@dataclass(frozen=True)
class Worker:
    session: Session
    binding: MaterializationInputBinding
    people: list[uuid.UUID]
    mapping_id: uuid.UUID
    relationship_id: uuid.UUID


def _seed_relationship(w: World, people: list[uuid.UUID]) -> uuid.UUID:
    with Session(w.owner_engine) as session:
        edge = EntityRelationship(
            project_id=w.f.project,
            tenant_id=w.f.tenant,
            from_entity_id=people[0],
            to_entity_id=people[1],
            relationship_type="member_of",
            properties={"_tabular": {"datatable_id": str(w.table_id)}},
        )
        session.add(edge)
        session.commit()
        return edge.id


def _review_status_rule(w: World) -> None:
    """A grant rule that reads a projection audit column, so refreshing it is protected input."""
    with Session(w.owner_engine) as session:
        create_rule(
            session,
            w.f.project,
            Actor(uuid.UUID(w.f.principal.principal_id), administrator=True),
            name="Review status team",
            rule=GrantRule(
                selector=PrincipalSelector(source="linked_entity"),
                scopes=(
                    GrantScope(
                        dimension_id=w.f.dimension,
                        values=RelatedValues(
                            path=(
                                RelationshipStep(
                                    relationship_type="member_of", direction="outgoing"
                                ),
                            ),
                            value=FieldValues(path=("review_status",)),
                        ),
                    ),
                ),
            ),
        )
        session.commit()


def _lineage_rule(w: World) -> None:
    """A grant rule that reads the lineage graph, so every edge write is protected input."""
    with Session(w.owner_engine) as session:
        create_rule(
            session,
            w.f.project,
            Actor(uuid.UUID(w.f.principal.principal_id), administrator=True),
            name="Lineage team",
            rule=GrantRule(
                selector=PrincipalSelector(source="linked_entity"),
                scopes=(
                    GrantScope(
                        dimension_id=w.f.dimension,
                        values=RelatedValues(
                            path=(
                                RelationshipStep(
                                    domain="lineage",
                                    relationship_type="produces",
                                    direction="incoming",
                                ),
                            ),
                            value=FieldValues(path=("properties", "team_id")),
                        ),
                    ),
                ),
            ),
        )
        session.commit()


@contextmanager
def _worker(w: World, monkeypatch, *, lineage: bool = False, review_status: bool = False):
    """A governed project, a claimed run, and the session that run's worker writes through."""
    with system(monkeypatch):
        people = _seed_people(w, 3)
        relationship = _seed_relationship(w, people)
        mapping_id = _prepare(w)
        with Session(w.owner_engine) as session:
            _setup(session, w.f)
        if lineage:
            _lineage_rule(w)
        if review_status:
            _review_status_rule(w)
        binding = _claim(w, mapping_id)
        try:
            with Session(w.owner_engine) as session, _installed_binding(session, binding):
                yield Worker(session, binding, people, mapping_id, relationship)
        finally:
            # Teardown removes this test's lineage rows; a live lineage rule would refuse that.
            with w.owner_engine.begin() as connection:
                connection.execute(
                    text("UPDATE access_rules SET enabled=false WHERE project_id=:p"),
                    {"p": w.f.project},
                )


def _refused_then_admitted(
    w: World,
    session: Session,
    write: Callable[[Session], Any],
    effect: Callable[[], Any],
    *,
    value_free_refusal: bool = False,
) -> None:
    """The first attempt dies at the database trigger; granting authority admits the retry.

    The set-based lineage writer re-raises the trigger's refusal without the
    row values it carried, so that one case asserts the value-free message.
    """
    if value_free_refusal:
        with pytest.raises(RuntimeError, match="lineage write was refused"):
            write(session)
            session.flush()
    else:
        with pytest.raises((DBAPIError, psycopg2.Error)) as error:
            write(session)
            session.flush()
        assert _sqlstate(error.value) == "42501"
    session.rollback()
    before = effect()
    _authority(w)
    write(session)
    session.flush()
    session.commit()
    assert effect() != before


def _evidence(w: World, canonical_name: str) -> tuple[int, int]:
    """(entities named this, access evidence rows attested for them)."""
    with Session(w.owner_engine) as session:
        return tuple(
            session.execute(
                text(
                    "SELECT count(DISTINCT x.id), count(e.target_id) FROM entities x "
                    "LEFT JOIN lodge_private.access_input_evidence e ON e.target_id=x.id "
                    "WHERE x.project_id=:p AND x.canonical_name=:name"
                ),
                {"p": w.f.project, "name": canonical_name},
            ).one()
        )


def _kept_inert_then_attested(
    w: World, session: Session, write: Callable[[Session], Any], canonical_name: str
) -> None:
    """A new entity is ordinary content: kept without authority, but with no access
    evidence, so grant evaluation ignores it. With authority the write is attested."""
    write(session)
    session.flush()
    session.commit()
    assert _evidence(w, canonical_name) == (1, 0)
    _authority(w)
    write(session)
    session.flush()
    session.commit()
    created, attested = _evidence(w, canonical_name)
    assert created == 2 and attested > 0


def _count(w: World, sql: str, **params: Any) -> Callable[[], Any]:
    def read() -> Any:
        with Session(w.owner_engine) as session:
            return session.execute(text(sql), {"p": w.f.project, **params}).all()

    return read


def _seed_relationship_support(w: World, worker: Worker) -> None:
    """Contribution evidence that makes the seeded relationship stale for this mapping."""
    session = worker.session
    session.add(
        OntologyRelationshipContribution(
            tenant_id=w.f.tenant,
            project_id=w.f.project,
            source_asset_kind="datatable",
            source_asset_id=w.table_id,
            relationship_id=worker.relationship_id,
            contribution_key="stale-key",
            relationship_type="member_of",
            source_locator={"row_key": "row-1"},
            evidence_locator={"row_key": "row-1"},
            status="active",
            projector_id="dml-projector",
            write_scope="dml-scope",
        )
    )
    session.add(
        EntityTabularContribution(
            tenant_id=w.f.tenant,
            project_id=w.f.project,
            datatable_id=w.table_id,
            mapping_id=worker.mapping_id,
            materialization_run_id=worker.binding.run_id,
            relationship_id=worker.relationship_id,
            relationship_key="stale-key",
            row_key="row-1",
        )
    )
    session.commit()


def _relationship_exists(w: World, worker: Worker) -> Callable[[], Any]:
    return _count(w, "SELECT id FROM entity_relationships WHERE id=:id", id=worker.relationship_id)


def _edges(w: World) -> Callable[[], Any]:
    return _count(w, "SELECT id FROM asset_edges WHERE created_by=:u", u=w.f.principal.principal_id)


def _purge(w: World, worker: Worker, current: Session) -> None:
    from types import SimpleNamespace

    from backend.modules.ontology.tabular_mapping.materialization.property_purge import (
        purge_stale_entity_properties,
    )

    purge_stale_entity_properties(
        current,
        mapping=current.get(TabularOntologyMapping, worker.mapping_id),
        validation=SimpleNamespace(
            property_mappings=[], time_series_properties=[], entity_type="person"
        ),
        tenant_id=w.f.tenant,
        materialized_entity_ids={worker.people[0]},
        projection_run_id=None,
    )


def _side_write_operation(w: World) -> Callable[[Session], None]:
    def operation(session: Session) -> None:
        session.add(
            Entity(
                project_id=w.f.project,
                tenant_id=w.f.tenant,
                entity_type="person",
                canonical_name="Side written",
                properties={"team_id": "side"},
            )
        )

    return operation


def _side_write(w: World, worker: Worker, **overrides: Any) -> None:
    from backend.modules.ontology.projection.async_runs import RUN_KIND
    from backend.workers.materialization_side_write import commit_materialization_side_write

    arguments: dict[str, Any] = {
        "get_session": lambda: Session(w.owner_engine),
        "tenant_id": w.f.tenant,
        "run_kind": RUN_KIND,
        "run_id": worker.binding.run_id,
        "lease_token": worker.binding.lease_token,
        "check_lease": lambda: None,
        "operation": _side_write_operation(w),
        "source_session": worker.session,
        **overrides,
    }
    commit_materialization_side_write(**arguments)


def _envelope(w: World, worker: Worker):
    from backend.modules.assets import AssetKind
    from backend.modules.ontology.projection.contract import start_projection_run

    with Session(w.owner_engine) as session:
        _run, envelope = start_projection_run(
            session,
            project_id=w.f.project,
            tenant_id=w.f.tenant,
            source_asset_kind=AssetKind.DATATABLE,
            source_asset_id=w.table_id,
            projector_id="dml-projector",
            write_scope="dml-scope",
            actor_id=worker.binding.actor_id,
            review_status="proposed",
        )
        session.commit()
    return envelope
