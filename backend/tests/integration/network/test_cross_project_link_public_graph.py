"""Shared graph bytes never carry another project's records (rule 7).

A packed graph or a public embed is the same bytes for every reader, so it
cannot follow the access of the project that owns a foreign endpoint. The open
population those artifacts draw from holds only the projection's own project,
and a public artifact of a projection that holds another project's nodes is
refused outright.
"""

from __future__ import annotations

import io

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.binary.public_transform import (
    transform_public_payload_to_stream,
)
from backend.core.network.projections.binary.public_transform_queries import (
    ForeignProjectionError,
    refuse_foreign_projection,
)
from backend.core.network.projections.binary.queries import (
    open_entity_predicate,
    open_relationship_predicate,
)
from backend.core.network.projections.gated_counts import project_has_record_access
from backend.core.ontology.registry.relationships import create_relationship
from backend.tests.support.branch_main_writes import projection_envelope
from backend.tests.support.cross_project_world import TYPE_NAME, add_entity, add_type, build_world

pytestmark = pytest.mark.integration


def _projection(session: Session, project):
    projection = materialize_network_graph_projection(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    session.commit()
    return projection


@pytest.fixture
def mixed(db_session: Session, project, admin_user):
    """Pat mentors Sam in the project and plays for a team another project owns."""

    world = build_world(db_session, project, admin_user.id)
    colleague = add_entity(db_session, world.home, "Sam", "person")
    add_type(db_session, world.home, name="mentors", to_type="person")
    db_session.commit()
    for target, relationship_type in ((colleague, "mentors"), (world.team, TYPE_NAME)):
        create_relationship(
            db_session,
            world.home.id,
            world.person.id,
            target.id,
            relationship_type,
            projection_envelope=projection_envelope(db_session, world.home),
        )
        db_session.commit()
    return world, colleague, _projection(db_session, world.home)


def test_the_open_population_holds_only_the_projects_own_records(
    db_session: Session, mixed
) -> None:
    world, colleague, projection = mixed
    params = {"projection_id": projection.id}

    nodes = set(
        db_session.execute(
            text(
                "SELECT node.entity_id FROM network_graph_projection_nodes node "
                "JOIN entities e ON e.id = node.entity_id "
                "WHERE node.projection_id = :projection_id " + open_entity_predicate("e")
            ),
            params,
        ).scalars()
    )
    edges = (
        db_session.execute(
            text(
                "SELECT edge.to_entity_id FROM network_graph_projection_edges edge "
                "WHERE edge.projection_id = :projection_id " + open_relationship_predicate("edge")
            ),
            params,
        )
        .scalars()
        .all()
    )

    assert nodes == {world.person.id, colleague.id}
    assert edges == [colleague.id]


def test_a_public_artifact_of_a_graph_with_foreign_nodes_is_refused(
    db_session: Session, mixed
) -> None:
    world, _colleague, projection = mixed

    with pytest.raises(ForeignProjectionError, match="another project"):
        refuse_foreign_projection(db_session, projection.id)
    # The transform refuses before it reads a byte of the packed source.
    with pytest.raises(ForeignProjectionError):
        transform_public_payload_to_stream(
            b"",
            io.BytesIO(),
            mode="overview",
            session=db_session,
            projection_id=projection.id,
            build_header=dict,
        )
    # The owner's own graph holds none of another project's nodes.
    refuse_foreign_projection(db_session, _projection(db_session, world.owner).id)


def test_a_linking_project_is_caller_dependent_and_its_owner_is_not(
    db_session: Session, mixed
) -> None:
    world, _colleague, _projection = mixed

    # Packed graphs, totals, metrics and paths of a caller-dependent project are
    # computed for each reader instead of served from stored, shared figures.
    assert project_has_record_access(db_session, world.home.id) is True
    assert project_has_record_access(db_session, world.owner.id) is False
