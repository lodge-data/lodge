"""World-stratum filtering across the world views.

The ontology graph (projection), the entity browser (read model), and the
workspace asset gallery must show only ``world``-stratum entities by default;
    operational types are process objects and
belong on their own surfaces. A project with no stratum data behaves exactly as
before (every type is world).
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, col, select

from backend.core.network.projections import (
    effective_excluded_entity_types,
    materialize_network_graph_projection,
    network_graph_signature,
)
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    STRATUM_WORLD,
)
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.assets import AssetKind, list_project_assets
from backend.modules.ontology import create_type_definition
from backend.modules.ontology.identity_resolution.type_scope import (
    non_world_entity_types,
    world_entity_types,
)
from backend.modules.ontology.read_model_entities import (
    active_entity_counts_by_type,
    active_entity_ids_for_project,
)

pytestmark = pytest.mark.unit


def _define_type(session: Session, project: Project, name: str, stratum: str) -> None:
    create_type_definition(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.replace("_", " ").title(),
        stratum=stratum,
    )


def _entity(session: Session, project: Project, entity_type: str, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        mention_count=1,
    )
    session.add(entity)
    return entity


# --- helper -----------------------------------------------------------------


def test_effective_excluded_entity_types_unions_all_non_world(
    db_session: Session, project: Project
) -> None:
    _define_type(db_session, project, "person", STRATUM_WORLD)
    _define_type(db_session, project, "email_draft", STRATUM_OPERATIONAL)
    _define_type(db_session, project, "campaign", STRATUM_OPERATIONAL)
    _define_type(db_session, project, "opportunity", STRATUM_OPERATIONAL)
    db_session.commit()

    excluded = effective_excluded_entity_types(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )

    assert set(excluded) == {"campaign", "email_draft", "opportunity"}
    assert world_entity_types(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    ) == frozenset({"person"})
    assert non_world_entity_types(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    ) == frozenset({"campaign", "email_draft", "opportunity"})


def test_effective_excluded_entity_types_empty_without_stratum_data(
    db_session: Session, project: Project
) -> None:
    # No type registry at all -> nothing excluded (pre-stratification).
    assert (
        effective_excluded_entity_types(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        == ()
    )
    _define_type(db_session, project, "person", STRATUM_WORLD)
    db_session.commit()
    # A registry of only world types still excludes nothing.
    assert (
        effective_excluded_entity_types(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        == ()
    )


# --- projection (ontology graph) -------------------------------------------


def test_projection_excludes_non_world_entities(db_session: Session, project: Project) -> None:
    person = _entity(db_session, project, "person", "Ada")
    draft = _entity(db_session, project, "email_draft", "Outreach to Ada")
    db_session.flush()
    # A relationship touching the operational entity must drop out too, because
    # its endpoint is no longer in the projection.
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=draft.id,
            to_entity_id=person.id,
            relationship_type="addressed_to",
            properties={},
        )
    )
    _define_type(db_session, project, "person", STRATUM_WORLD)
    _define_type(db_session, project, "email_draft", STRATUM_OPERATIONAL)
    db_session.commit()

    projection = materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    db_session.commit()

    node_ids = {
        row.entity_id
        for row in db_session.exec(
            select(NetworkGraphProjectionNode).where(
                col(NetworkGraphProjectionNode.projection_id) == projection.id
            )
        ).all()
    }
    edge_rows = db_session.exec(
        select(NetworkGraphProjectionEdge).where(
            col(NetworkGraphProjectionEdge.projection_id) == projection.id
        )
    ).all()

    assert node_ids == {person.id}
    assert draft.id not in node_ids
    assert edge_rows == []


def test_projection_includes_everything_without_stratum_data(
    db_session: Session, project: Project
) -> None:
    # Same shape, but no type definitions -> no regression, both entities show.
    person = _entity(db_session, project, "person", "Ada")
    draft = _entity(db_session, project, "email_draft", "Outreach to Ada")
    db_session.commit()

    projection = materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    db_session.commit()

    node_ids = {
        row.entity_id
        for row in db_session.exec(
            select(NetworkGraphProjectionNode).where(
                col(NetworkGraphProjectionNode.projection_id) == projection.id
            )
        ).all()
    }
    assert node_ids == {person.id, draft.id}


def test_signature_invalidates_when_type_is_stratified(
    db_session: Session, project: Project
) -> None:
    _entity(db_session, project, "person", "Ada")
    _entity(db_session, project, "email_draft", "Outreach to Ada")
    db_session.commit()

    before = network_graph_signature(db_session, project_id=project.id, tenant_id=project.tenant_id)

    # Marking email_draft operational must change the projection inputs even
    # though no entity/relationship row changed.
    _define_type(db_session, project, "email_draft", STRATUM_OPERATIONAL)
    db_session.commit()

    after = network_graph_signature(db_session, project_id=project.id, tenant_id=project.tenant_id)
    assert after != before


# --- read model (entity browser) -------------------------------------------


def test_read_model_world_only_excludes_non_world(db_session: Session, project: Project) -> None:
    person = _entity(db_session, project, "person", "Ada")
    draft = _entity(db_session, project, "email_draft", "Outreach to Ada")
    _define_type(db_session, project, "person", STRATUM_WORLD)
    _define_type(db_session, project, "email_draft", STRATUM_OPERATIONAL)
    db_session.commit()

    world_only = active_entity_ids_for_project(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        world_only=True,
    )
    revealed = active_entity_ids_for_project(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        world_only=False,
    )

    assert set(world_only) == {person.id}
    assert set(revealed) == {person.id, draft.id}


def test_read_model_world_only_reads_a_named_operational_type(
    db_session: Session, project: Project
) -> None:
    _entity(db_session, project, "person", "Ada")
    draft = _entity(db_session, project, "email_draft", "Outreach to Ada")
    _define_type(db_session, project, "person", STRATUM_WORLD)
    _define_type(db_session, project, "email_draft", STRATUM_OPERATIONAL)
    db_session.commit()

    # Naming the type is an explicit request for its rows; the world view only
    # hides operational types from an unfiltered browse.
    ids = active_entity_ids_for_project(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="email_draft",
        world_only=True,
    )
    assert set(ids) == {draft.id}

    # The counts of the same named type agree with the listing. They count
    # under `read`, the operation this fixture admits, so only the world
    # filter decides what is left out.
    counts = active_entity_counts_by_type(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_types=["email_draft"],
        world_only=True,
        operation="read",
    )
    assert counts == {"email_draft": 1}


def test_read_model_world_only_no_regression_without_stratum(
    db_session: Session, project: Project
) -> None:
    person = _entity(db_session, project, "person", "Ada")
    draft = _entity(db_session, project, "email_draft", "Outreach to Ada")
    db_session.commit()

    # No stratum data: world_only must still return everything.
    ids = active_entity_ids_for_project(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        world_only=True,
    )
    assert set(ids) == {person.id, draft.id}


@pytest.mark.usefixtures("acting_admin")
def test_entity_counts_by_type_world_only(db_session: Session, project: Project) -> None:
    _entity(db_session, project, "person", "Ada")
    _entity(db_session, project, "person", "Grace")
    _entity(db_session, project, "email_draft", "Outreach")
    _define_type(db_session, project, "person", STRATUM_WORLD)
    _define_type(db_session, project, "email_draft", STRATUM_OPERATIONAL)
    db_session.commit()

    world_only = active_entity_counts_by_type(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        world_only=True,
    )
    revealed = active_entity_counts_by_type(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        world_only=False,
    )

    assert world_only == {"person": 2}
    assert revealed == {"person": 2, "email_draft": 1}


# --- workspace asset gallery -----------------------------------------------


def test_workspace_listing_excludes_non_world_entities(db_session: Session) -> None:
    # Null-tenant project so the tenant-less list path (no request scope) sees
    # the rows, matching the other workspace listing unit tests. The workspace
    # endpoint resolves the non-world set once and passes it in; here we pass it
    # directly to exercise the listing predicate.
    from backend.tests.unit.apps.workspace_service_test_helpers import (
        _make_project,
        _make_user,
    )

    user = _make_user(db_session)
    project = _make_project(db_session, user.id)
    person = _entity(db_session, project, "person", "Ada")
    draft = _entity(db_session, project, "email_draft", "Outreach to Ada")
    _define_type(db_session, project, "person", STRATUM_WORLD)
    _define_type(db_session, project, "email_draft", STRATUM_OPERATIONAL)
    db_session.commit()

    excluded = sorted(
        non_world_entity_types(db_session, tenant_id=project.tenant_id, project_id=project.id)
    )
    assert excluded == ["email_draft"]

    world_only = list_project_assets(
        db_session, project.id, kinds=[AssetKind.ENTITY], excluded_entity_types=excluded
    )
    revealed = list_project_assets(db_session, project.id, kinds=[AssetKind.ENTITY])

    assert {row.id for row in world_only} == {person.id}
    assert {row.id for row in revealed} == {person.id, draft.id}


def test_workspace_listing_no_regression_without_stratum(db_session: Session) -> None:
    from backend.tests.unit.apps.workspace_service_test_helpers import (
        _make_project,
        _make_user,
    )

    user = _make_user(db_session)
    project = _make_project(db_session, user.id)
    person = _entity(db_session, project, "person", "Ada")
    draft = _entity(db_session, project, "email_draft", "Outreach to Ada")
    db_session.commit()

    # No stratum data -> default listing still shows both.
    rows = list_project_assets(db_session, project.id, kinds=[AssetKind.ENTITY])
    assert {row.id for row in rows} == {person.id, draft.id}


def test_unregistered_type_is_treated_as_world(db_session: Session, project: Project) -> None:
    # A registry exists but this entity's type has no row: unknown stratum is
    # kept (world), matching resolution's conservative fallback.
    person = _entity(db_session, project, "person", "Ada")
    orphan = _entity(db_session, project, "mystery_kind", "Unclassified")
    _define_type(db_session, project, "person", STRATUM_WORLD)
    _define_type(db_session, project, "email_draft", STRATUM_OPERATIONAL)
    db_session.commit()

    world_only = active_entity_ids_for_project(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        world_only=True,
    )
    assert set(world_only) == {person.id, orphan.id}
