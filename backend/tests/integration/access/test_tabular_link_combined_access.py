"""A person's mapping run may write a link whose combined requirement is new.

A link's requirement combines its endpoints' requirements. The first link
between an athlete record and a person creates that combination inside the
INSERT, and the row security write check used to read visibility through the
statement's snapshot, from before the combination existed. A pipeline run as a
person who could see both records then failed with "new row violates row-level
security policy", and passed only when a system run, which bypasses row
security, wrote the link first.

The write check must accept the link for a person the combination is visible
to, and still refuse it for one whose current grants do not allow it.
"""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import EntityRelationship
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.observations.positional import apply_observation_rows
from backend.modules.ontology.tabular_mapping import materialize_tabular_ontology_mapping
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _mapping,
    _seed_ontology,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import system
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401

pytestmark = pytest.mark.integration

_ROWS = [{"athlete_key": "Athlete One"}]


@pytest.fixture
def roster(owner_engine, access_fixture, monkeypatch):  # noqa: F811
    """An athlete record and its person, each restricted, and not linked.

    In production the athlete row reached its sheet before the person row, so
    the record existed for a while without its link. Here both mappings run,
    then the link is removed, leaving the same state: each record carries its
    own requirement and no record has carried their combination.
    """
    f = access_fixture
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(owner_engine) as session:
        _seed_ontology(
            session,
            project_id=f.project,
            tenant_id=f.tenant,
            entity_types=["athlete_record", "person"],
            relationship_types=[("athlete_record_for", "athlete_record", "person")],
        )
        project = session.get(Project, f.project)
        table = ingest(session, project, pd.DataFrame(_ROWS), "athletes")
        people = ingest(session, project, pd.DataFrame(_ROWS), "people")
        person = _mapping(
            session,
            people,
            entity_type="person",
            identity_columns=["athlete_key"],
            name_column="athlete_key",
        )
        athlete = _mapping(
            session,
            table,
            entity_type="athlete_record",
            identity_columns=["athlete_key"],
            name_column="athlete_key",
            relationship_mappings=[
                {
                    "relationship_type": "athlete_record_for",
                    "source_columns": ["athlete_key"],
                    "target_mapping_id": str(person.id),
                    "target_identity_columns": ["athlete_key"],
                    "target_entity_type": "person",
                }
            ],
        )
        # The mappings' own scheduled runs, which run as the system worker.
        with system(monkeypatch):
            for mapping, source in ((person, people), (athlete, table)):
                run = materialize_tabular_ontology_mapping(
                    session,
                    mapping=mapping,
                    datatable=source,
                    tenant_id=f.tenant,
                    actor_id=None,
                    include_inferred_relationships=False,
                )
                assert run.status == "completed", run.failures
                session.commit()
        session.execute(
            text(
                "DELETE FROM entity_relationships "
                "WHERE project_id = :p AND relationship_type = 'athlete_record_for'"
            ),
            {"p": f.project},
        )
        _restrict(session, f, "athlete_record", f.first, f.second)
        _restrict(session, f, "person", f.second)
        session.commit()
        table_id, mapping_id = table.id, athlete.id
    yield f, table_id, mapping_id
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM asset_edges WHERE created_by = :u"), {"u": f.principal.principal_id}
        )
        connection.execute(
            text("UPDATE tenants SET status = 'deleted', deleted_at = now() WHERE id = :t"),
            {"t": f.tenant},
        )


def _restrict(session: Session, f: AccessFixture, entity_type: str, *keys: uuid.UUID) -> None:
    requirement = AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset(keys))}))
    session.execute(
        text(
            "UPDATE entities SET own_access_tuple_id = :tuple "
            "WHERE project_id = :p AND entity_type = :type"
        ),
        {
            "tuple": intern_requirements(session, f.project, requirement),
            "p": f.project,
            "type": entity_type,
        },
    )


def _grant(owner_engine, f: AccessFixture, *, keys=(), dimensions=()) -> None:
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=keys,
            dimension_ids=dimensions,
        )
        session.commit()


def _apply_as_person(engine, f: AccessFixture, table_id: uuid.UUID, mapping_id: uuid.UUID):
    """The pipeline's mapping step, run as the person through the runtime role."""
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        visible = session.execute(
            text("SELECT count(*) FROM entities WHERE project_id = :p"), {"p": f.project}
        ).scalar_one()
        assert visible == 2, "the person can see both records"
        apply_observation_rows(
            session,
            project=session.get(Project, f.project),
            datatable=session.get(DataTable, table_id),
            mapping=session.get(TabularOntologyMapping, mapping_id),
            frame=pd.DataFrame(_ROWS),
            materialization_source="test:athletes",
            projection_trigger_kind="pipeline_apply_mapping",
            actor_id=uuid.UUID(f.principal.principal_id),
            relationships=False,
            force_materialization=True,
        )
        session.commit()


@pytest.mark.parametrize(
    "whole_dimension", [True, False], ids=["whole-dimension-grant", "key-grant"]
)
def test_a_person_who_sees_both_records_writes_their_first_link(
    engine, owner_engine, roster, whole_dimension
):
    f, table_id, mapping_id = roster
    if whole_dimension:
        _grant(owner_engine, f, dimensions=[f.dimension])
    else:
        _grant(owner_engine, f, keys=[f.second])

    _apply_as_person(engine, f, table_id, mapping_id)

    with Session(owner_engine) as session:
        requirements = session.execute(
            text(
                "SELECT t.scope_requirements FROM entity_relationships r "
                "JOIN access_tuples t ON t.id = r.access_tuple_id "
                "WHERE r.project_id = :p AND r.relationship_type = 'athlete_record_for'"
            ),
            {"p": f.project},
        ).scalar_one()
    # The link requires what each endpoint requires: both requirements, not either.
    assert sorted(sorted(r["acceptable_keys"]) for r in requirements) == sorted(
        [sorted([str(f.first), str(f.second)]), [str(f.second)]]
    )


def test_a_person_without_a_grant_for_the_combination_cannot_write_the_link(
    engine, owner_engine, roster
):
    f, _table_id, _mapping_id = roster
    # Visibility recorded for each endpoint with no grant behind it, as a refresh
    # that has not yet caught up with a withdrawn grant leaves it. The new
    # combination is decided from the current grants, which allow nothing.
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO principal_visible_tuples "
                "(tenant_id, project_id, principal_kind, principal_id, tuple_id) "
                "SELECT DISTINCT tenant_id, project_id, :kind, :id, access_tuple_id "
                "FROM entities WHERE project_id = :p"
            ),
            {"kind": f.principal.kind, "id": f.principal.principal_id, "p": f.project},
        )
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        athlete, person = (
            session.execute(
                text("SELECT id FROM entities WHERE project_id = :p AND entity_type = :t"),
                {"p": f.project, "t": entity_type},
            ).scalar_one()
            for entity_type in ("athlete_record", "person")
        )
        session.add(
            EntityRelationship(
                project_id=f.project,
                tenant_id=f.tenant,
                from_entity_id=athlete,
                to_entity_id=person,
                relationship_type="athlete_record_for",
                properties={},
            )
        )
        with pytest.raises(ProgrammingError, match="lodge_record_access"):
            session.flush()
