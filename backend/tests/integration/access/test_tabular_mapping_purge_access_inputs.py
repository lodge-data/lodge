"""A mapping purge in a governed project archives outputs under the requester's authority."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import get_access_principal
from backend.core.ontology.purge.mapping import purge_tabular_mapping_outputs
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    append_relationship_bundle_observation,
    new_relationship_bundle_value,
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
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
)
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.fixture
def governed_output(owner_engine: Engine, access_fixture: AccessFixture) -> Iterator[dict]:
    """A retired mapping whose only output is a record an enabled grant rule reads."""

    f = access_fixture
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        project = session.get(Project, f.project)
        assert project is not None
        table = _datatable(session, project, name="Staff", columns=_columns("email", "name"))
        mapping = _mapping(
            session,
            table,
            entity_type="staff_member",
            identity_columns=["email"],
            name_column="name",
        )
        mapping.status = "retired"
        session.add(mapping)
        run = TabularOntologyMaterializationRun(
            tenant_id=mapping.tenant_id,
            project_id=mapping.project_id,
            datatable_id=mapping.datatable_id,
            mapping_id=mapping.id,
            schema_fingerprint=mapping.schema_fingerprint,
            status="completed",
        )
        staff = Entity(
            tenant_id=f.tenant,
            project_id=f.project,
            entity_type="staff_member",
            canonical_name="Duplicate Staff",
            source_mapping_id=mapping.id,
            properties={"team_id": "first"},
        )
        session.add_all([run, staff])
        session.flush()
        session.add(
            EntityTabularContribution(
                tenant_id=mapping.tenant_id,
                project_id=mapping.project_id,
                datatable_id=mapping.datatable_id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                entity_id=staff.id,
                row_key="duplicate@example.com",
                source_columns={},
                identity_values={},
            )
        )
        bundle = new_relationship_bundle_value(
            tenant_id=mapping.tenant_id,
            project_id=mapping.project_id,
            project_branch_id=None,
            mapping_id=mapping.id,
            projection_run_id=None,
            relationship_projection_run_id=None,
            source_entity_id=staff.id,
            row_key="duplicate@example.com",
        )
        append_relationship_bundle_observation(
            bundle,
            relationship_id=uuid.uuid4(),
            target_entity_id=uuid.uuid4(),
            evidence_id=uuid.uuid4(),
            mapping_ordinal=0,
            valid_from=None,
            valid_to=None,
        )
        session.connection().execute(TabularRelationshipBundle.__table__.insert(), [bundle])
        create_rule(
            session,
            f.project,
            Actor(actor, administrator=True),
            name="Managed athletes",
            rule=GrantRule(
                selector=PrincipalSelector(source="linked_entity"),
                scopes=(
                    GrantScope(
                        dimension_id=f.dimension,
                        values=RelatedValues(
                            path=(
                                RelationshipStep(relationship_type="manages", direction="outgoing"),
                            ),
                            value=FieldValues(path=("properties", "team_id")),
                        ),
                    ),
                ),
            ),
        )
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,"
                "holder_kind,holder_id,may_grant) VALUES (:t,:p,:d,'user',:u,true)"
            ),
            {"t": f.tenant, "p": f.project, "d": f.dimension, "u": actor},
        )
        session.commit()
        ids = {"mapping": mapping.id, "table": table.id, "staff": staff.id, "actor": actor}
    try:
        yield ids
    finally:
        with owner_engine.begin() as connection:
            # The rule guards these rows, so it goes before they do.
            connection.execute(
                text("DELETE FROM access_rules WHERE project_id=:p"), {"p": f.project}
            )
            connection.execute(
                text("DELETE FROM tabular_relationship_bundles WHERE mapping_id=:m"),
                {"m": ids["mapping"]},
            )
            connection.execute(
                text("DELETE FROM entity_tabular_contributions WHERE mapping_id=:m"),
                {"m": ids["mapping"]},
            )
            connection.execute(
                text("DELETE FROM tabular_ontology_materialization_runs WHERE mapping_id=:m"),
                {"m": ids["mapping"]},
            )
            connection.execute(
                text("DELETE FROM entities WHERE source_mapping_id=:m"), {"m": ids["mapping"]}
            )
            connection.execute(
                text("DELETE FROM tabular_ontology_mappings WHERE id=:m"), {"m": ids["mapping"]}
            )
            connection.execute(text("DELETE FROM data_tables WHERE id=:t"), {"t": ids["table"]})


def _purge(
    session: Session,
    mapping_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    progress: list[object] | None = None,
) -> None:
    mapping = session.get(TabularOntologyMapping, mapping_id)
    assert mapping is not None
    purge_tabular_mapping_outputs(
        session,
        mapping=mapping,
        tenant_id=mapping.tenant_id,
        actor_id=actor_id,
        dry_run=False,
        progress_callback=(
            (lambda stage, _counts: progress.append((stage, get_access_principal())))
            if progress is not None
            else None
        ),
    )


def _archived_at(owner_engine: Engine, entity_id: uuid.UUID) -> object:
    with Session(owner_engine) as session:
        return session.scalar(
            text("SELECT archived_at FROM entities WHERE id=:id"), {"id": entity_id}
        )


# The purge worker connects as the table owner, as these tests do.


def test_purge_without_a_requester_cannot_archive_a_rule_input(
    owner_engine: Engine, governed_output: dict
) -> None:
    with Session(owner_engine) as session:
        with pytest.raises(DBAPIError) as error:
            _purge(session, governed_output["mapping"], None)
        assert error.value.orig.pgcode == "42501"
    assert _archived_at(owner_engine, governed_output["staff"]) is None


def test_purge_archives_a_rule_input_under_the_requester_authority(
    owner_engine: Engine, governed_output: dict
) -> None:
    progress: list[object] = []
    with Session(owner_engine) as session:
        _purge(session, governed_output["mapping"], governed_output["actor"], progress)
        session.commit()
        bundles = session.scalar(
            text("SELECT count(*) FROM tabular_relationship_bundles WHERE mapping_id=:m"),
            {"m": governed_output["mapping"]},
        )
    assert _archived_at(owner_engine, governed_output["staff"]) is not None
    assert bundles == 0
    # Checkpoints, the bundle purge's included, run as the worker, not the requester.
    # One report before the bundle purge, one from its page checkpoint.
    assert [stage for stage, _ in progress].count("deleting_relationships") == 2
    assert all(principal is None for _stage, principal in progress)
