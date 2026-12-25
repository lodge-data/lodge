"""A merge keeps every spatial row where it was stored and presents it on the survivor.

Merges are revision memberships: the merged-away entity's site-model roots,
geometry, CAD node bindings and frame transforms stay stored under its id, so
a split restores them. Spatial readers present them on the survivor, applying
the rules the physical merge used to resolve collisions.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.spatial.site_model_scope import site_model_child_query, visible_site_model_query
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.site_models import (
    SiteModelEntityGeometry,
    SiteModelVersion,
    SpatialFrameTransform,
)
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.modules.ontology.spatial.beliefs import current_frame_beliefs
from backend.modules.ontology.spatial.merged_identities import (
    MergedVisualNodeAmbiguityError,
    present_geometries,
    present_site_models,
    site_model_identity_fold,
)
from backend.modules.ontology.spatial.placements import _models_for_frames
from backend.modules.ontology.spatial.snapshots import capture_spatial_world_snapshot
from backend.tests.support.guest_access import define_dimension, owner_role, restrict_entity

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture(autouse=True)
def merge_actor(db_session: Session, project: Project):
    """Merges write protected values as an accountable person, the project owner."""
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        yield


def _entity(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="room",
        canonical_name=name,
    )
    session.add(entity)
    session.flush()
    return entity


def _merge(session: Session, project: Project, keeper: Entity, duplicate: Entity) -> None:
    merge_entity_batch(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        keeper_entity_id=keeper.id,
        duplicate_entity_ids=[duplicate.id],
        actor_id=None,
        canonical_name=None,
        note="same room",
    )
    session.commit()
    session.expire_all()


def _projection_run(session: Session, project: Project) -> OntologyProjectionRun:
    run = OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="entity",
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="merge_spatial_contract",
        write_scope=f"test:{uuid.uuid4()}",
    )
    session.add(run)
    session.flush()
    return run


def _source_file(session: Session, project: Project, name: str) -> FileAsset:
    source = FileAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        filename=f"{name}.glb",
        content_type="model/gltf-binary",
        size_bytes=1,
        blob_key=f"tests/{uuid.uuid4()}.glb",
        content_hash=uuid.uuid4().hex + uuid.uuid4().hex,
    )
    session.add(source)
    session.flush()
    return source


def _site_model(
    session: Session,
    project: Project,
    entity: Entity,
    *,
    version: int,
) -> SiteModelVersion:
    model = SiteModelVersion(
        tenant_id=project.tenant_id,
        project_id=project.id,
        facility_entity_id=entity.id,
        source_file_id=_source_file(session, project, f"model-{uuid.uuid4()}").id,
        name=f"{entity.canonical_name} model",
        version=version,
        source_format="glb",
        status="ready",
        manifest={"root": "model.glb", "paths": ["model.glb"]},
        activated_at=datetime.now(timezone.utc),
    )
    session.add(model)
    session.flush()
    return model


def _box_geometry(
    session: Session,
    project: Project,
    model: SiteModelVersion,
    entity: Entity,
    run: OntologyProjectionRun,
) -> SiteModelEntityGeometry:
    geometry = SiteModelEntityGeometry(
        tenant_id=project.tenant_id,
        project_id=project.id,
        site_model_id=model.id,
        entity_id=entity.id,
        geometry_kind="box",
        width_m=1.0,
        depth_m=1.0,
        height_m=1.0,
        projection_run_id=run.id,
        projector_id=run.projector_id,
        write_scope=run.write_scope,
    )
    session.add(geometry)
    session.flush()
    return geometry


def _glb_geometry(
    session: Session,
    project: Project,
    model: SiteModelVersion,
    entity: Entity,
    run: OntologyProjectionRun,
    bindings: list[tuple[Entity, list[str]]],
) -> SiteModelEntityGeometry:
    source = _source_file(session, project, f"assembly-{uuid.uuid4()}")
    geometry = SiteModelEntityGeometry(
        tenant_id=project.tenant_id,
        project_id=project.id,
        site_model_id=model.id,
        entity_id=entity.id,
        geometry_kind="glb",
        source_file_id=source.id,
        source_content_hash=source.content_hash,
        storage_path="entity-geometry/payload.glb",
        visual_node_paths=[path for _target, path in bindings],
        visual_node_bindings=[
            {"entity_id": str(target.id), "node_path": path} for target, path in bindings
        ],
        projection_run_id=run.id,
        projector_id=run.projector_id,
        write_scope=run.write_scope,
    )
    session.add(geometry)
    session.flush()
    return geometry


def _transform(
    session: Session,
    project: Project,
    model: SiteModelVersion,
    child: Entity,
    parent: Entity,
    run: OntologyProjectionRun,
) -> SpatialFrameTransform:
    transform = SpatialFrameTransform(
        tenant_id=project.tenant_id,
        project_id=project.id,
        site_model_id=model.id,
        child_entity_id=child.id,
        parent_entity_id=parent.id,
        x_m=1.0,
        y_m=2.0,
        z_m=3.0,
        projection_run_id=run.id,
        projector_id=run.projector_id,
        write_scope=run.write_scope,
    )
    session.add(transform)
    session.flush()
    return transform


def _presented_geometries(
    session: Session, model: SiteModelVersion
) -> list[SiteModelEntityGeometry]:
    stored = list(session.exec(site_model_child_query(SiteModelEntityGeometry, model=model)).all())
    return present_geometries(
        stored, site_model_identity_fold(session, model=model, geometries=stored)
    )


def _snapshot_entities(session: Session, model: SiteModelVersion) -> dict[str, dict]:
    snapshot = capture_spatial_world_snapshot(session, model=model)
    return {item["id"]: item for item in snapshot.snapshot["entities"]}


def test_entity_merge_preserves_site_model_geometry_and_frame_state(
    db_session: Session,
    project: Project,
) -> None:
    keeper = _entity(db_session, project, "Canonical room")
    victim = _entity(db_session, project, "Duplicate room")
    child = _entity(db_session, project, "Counter")
    run = _projection_run(db_session, project)
    model = _site_model(db_session, project, victim, version=1)
    geometry = _box_geometry(db_session, project, model, victim, run)
    child_geometry = _box_geometry(db_session, project, model, child, run)
    transform = _transform(db_session, project, model, child, victim, run)
    keeper_id, victim_id, child_id = keeper.id, victim.id, child.id
    db_session.commit()

    _merge(db_session, project, keeper, victim)

    # Stored rows stay exactly as written, so a split restores them.
    assert db_session.get(SiteModelVersion, model.id).facility_entity_id == victim_id
    assert db_session.get(SiteModelEntityGeometry, geometry.id).entity_id == victim_id
    assert db_session.get(SpatialFrameTransform, transform.id).parent_entity_id == victim_id

    model = db_session.get(SiteModelVersion, model.id)
    assert (
        present_site_models(db_session, project_id=project.id, models=[model])[
            model.id
        ].facility_entity_id
        == keeper_id
    )
    assert _models_for_frames(db_session, project_id=project.id, frame_ids={keeper_id}) == {
        keeper_id: model
    }
    assert sorted(
        (row.id, row.entity_id) for row in _presented_geometries(db_session, model)
    ) == sorted([(geometry.id, keeper_id), (child_geometry.id, child_id)])
    beliefs = current_frame_beliefs(db_session, model=model, as_of=datetime.now(timezone.utc))
    assert beliefs.root_entity_id == keeper_id
    assert [(row.id, row.child_entity_id, row.parent_entity_id) for row in beliefs.transforms] == [
        (transform.id, child_id, keeper_id)
    ]

    snapshot = capture_spatial_world_snapshot(db_session, model=model)
    assert snapshot.snapshot["site_model"]["facility_entity_id"] == str(keeper_id)
    entities = {item["id"]: item for item in snapshot.snapshot["entities"]}
    assert set(entities) == {str(keeper_id), str(child_id)}
    assert entities[str(keeper_id)]["frame"]["root"] is True
    assert entities[str(keeper_id)]["geometry"]["binding_id"] == str(geometry.id)
    assert entities[str(child_id)]["frame"]["transform_id"] == str(transform.id)
    assert entities[str(child_id)]["frame"]["parent_entity_id"] == str(keeper_id)
    assert entities[str(child_id)]["frame"]["frame_path_entity_ids"] == [
        str(child_id),
        str(keeper_id),
    ]


def test_entity_merge_repoints_cad_visual_node_part_identity(
    db_session: Session,
    project: Project,
) -> None:
    root = _entity(db_session, project, "Vehicle")
    assembly = _entity(db_session, project, "Payload assembly")
    keeper = _entity(db_session, project, "Canonical camera")
    victim = _entity(db_session, project, "Duplicate camera")
    run = _projection_run(db_session, project)
    model = _site_model(db_session, project, root, version=1)
    geometry = _glb_geometry(
        db_session, project, model, assembly, run, [(victim, ["Payload", "Camera"])]
    )
    _transform(db_session, project, model, assembly, root, run)
    keeper_id, victim_id, assembly_id = keeper.id, victim.id, assembly.id
    db_session.commit()

    _merge(db_session, project, keeper, victim)

    assert db_session.get(SiteModelEntityGeometry, geometry.id).visual_node_bindings == [
        {"entity_id": str(victim_id), "node_path": ["Payload", "Camera"]}
    ]
    model = db_session.get(SiteModelVersion, model.id)
    presented = {row.id: row for row in _presented_geometries(db_session, model)}
    assert presented[geometry.id].visual_node_bindings == [
        {"entity_id": str(keeper_id), "node_path": ["Payload", "Camera"]}
    ]
    entities = _snapshot_entities(db_session, model)
    assert str(victim_id) not in entities
    assert entities[str(assembly_id)]["geometry"]["visual_node_bindings"] == [
        {"entity_id": str(keeper_id), "node_path": ["Payload", "Camera"]}
    ]
    embedded = entities[str(keeper_id)]["frame"]["embedded_visual"]
    assert embedded["source_entity_id"] == str(assembly_id)
    assert embedded["binding_id"] == str(geometry.id)


def test_entity_merge_that_makes_a_visual_node_identity_ambiguous_is_an_error(
    db_session: Session,
    project: Project,
) -> None:
    root = _entity(db_session, project, "Vehicle")
    assembly = _entity(db_session, project, "Payload assembly")
    keeper = _entity(db_session, project, "Canonical camera")
    victim = _entity(db_session, project, "Duplicate camera")
    run = _projection_run(db_session, project)
    model = _site_model(db_session, project, root, version=1)
    geometry = _glb_geometry(
        db_session,
        project,
        model,
        assembly,
        run,
        [(keeper, ["Payload", "Left"]), (victim, ["Payload", "Right"])],
    )
    _transform(db_session, project, model, assembly, root, run)
    stored_bindings = list(geometry.visual_node_bindings)
    db_session.commit()

    _merge(db_session, project, keeper, victim)

    assert db_session.get(SiteModelEntityGeometry, geometry.id).visual_node_bindings == (
        stored_bindings
    )
    model = db_session.get(SiteModelVersion, model.id)
    with pytest.raises(MergedVisualNodeAmbiguityError):
        capture_spatial_world_snapshot(db_session, model=model)


def test_entity_merge_resolves_spatial_uniqueness_without_deleting_models(
    db_session: Session,
    project: Project,
) -> None:
    keeper = _entity(db_session, project, "Canonical room")
    victim = _entity(db_session, project, "Duplicate room")
    run = _projection_run(db_session, project)
    keeper_model = _site_model(db_session, project, keeper, version=1)
    victim_model = _site_model(db_session, project, victim, version=1)
    keeper_geometry = _box_geometry(db_session, project, victim_model, keeper, run)
    victim_geometry = _box_geometry(db_session, project, victim_model, victim, run)
    self_loop_after_merge = _transform(db_session, project, victim_model, victim, keeper, run)
    keeper_id, victim_id = keeper.id, victim.id
    db_session.commit()

    _merge(db_session, project, keeper, victim)

    # Nothing is renumbered, repointed or deleted in storage.
    stored_models = [
        db_session.get(SiteModelVersion, keeper_model.id),
        db_session.get(SiteModelVersion, victim_model.id),
    ]
    assert [(row.facility_entity_id, row.version) for row in stored_models] == [
        (keeper_id, 1),
        (victim_id, 1),
    ]
    assert db_session.get(SiteModelEntityGeometry, victim_geometry.id).entity_id == victim_id
    assert db_session.get(SpatialFrameTransform, self_loop_after_merge.id) is not None

    presented = present_site_models(db_session, project_id=project.id, models=stored_models)
    assert sorted(
        (presented[row.id].version, row.id, presented[row.id].facility_entity_id)
        for row in stored_models
    ) == [(1, keeper_model.id, keeper_id), (2, victim_model.id, keeper_id)]

    victim_model = stored_models[1]
    assert [row.id for row in _presented_geometries(db_session, victim_model)] == [
        keeper_geometry.id
    ]
    beliefs = current_frame_beliefs(
        db_session, model=victim_model, as_of=datetime.now(timezone.utc)
    )
    assert self_loop_after_merge.id not in beliefs.candidate_transforms_by_id
    assert beliefs.transforms == []

    snapshot = capture_spatial_world_snapshot(db_session, model=victim_model)
    assert snapshot.snapshot["site_model"]["version"] == 2
    assert [
        (item["id"], item["geometry"]["binding_id"]) for item in snapshot.snapshot["entities"]
    ] == [(str(keeper_id), str(keeper_geometry.id))]


def test_branch_entity_merge_does_not_mutate_an_inherited_main_site_model(
    db_session: Session,
    project: Project,
) -> None:
    keeper = _entity(db_session, project, "Canonical room")
    victim = _entity(db_session, project, "Duplicate room")
    model = _site_model(db_session, project, victim, version=1)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"merge-spatial-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    keeper_id, victim_id, model_id = keeper.id, victim.id, model.id

    with project_branch_scope(branch.id):
        _merge(db_session, project, keeper, victim)
        # The branch merges onto its own working copy of the keeper, and reads
        # the inherited Main model presented on that survivor.
        keeper_copy_id = db_session.exec(
            select(ProjectBranchChange.resource_id)
            .where(col(ProjectBranchChange.branch_id) == branch.id)
            .where(col(ProjectBranchChange.resource_kind) == AssetKind.ENTITY.value)
            .where(col(ProjectBranchChange.logical_resource_id) == keeper_id)
            .execution_options(include_all_project_branches=True)
        ).one()
        model = db_session.exec(visible_site_model_query(model_id)).one()
        assert (
            present_site_models(db_session, project_id=project.id, models=[model])[
                model.id
            ].facility_entity_id
            == keeper_copy_id
        )

    db_session.expire_all()
    model = db_session.get(SiteModelVersion, model_id)
    assert model.facility_entity_id == victim_id
    assert (
        present_site_models(db_session, project_id=project.id, models=[model])[
            model.id
        ].facility_entity_id
        == victim_id
    )


def test_restricted_member_geometry_stays_off_an_open_survivor(
    db_session: Session,
    project: Project,
) -> None:
    keeper = _entity(db_session, project, "Open room")
    restricted = _entity(db_session, project, "Restricted room")
    run = _projection_run(db_session, project)
    model = _site_model(db_session, project, keeper, version=1)
    restricted_geometry = _box_geometry(db_session, project, model, restricted, run)
    restricted_transform = _transform(db_session, project, model, restricted, keeper, run)
    keys = define_dimension(db_session, project, "merge_spatial_access", ["staff"])
    restrict_entity(db_session, keys, restricted.id, "staff")
    keeper_id, restricted_id, model_id = keeper.id, restricted.id, model.id
    geometry_id, transform_id = restricted_geometry.id, restricted_transform.id
    # Flushed, not committed: a commit would expire the restricted entity,
    # which the merging person cannot read back.
    db_session.flush()

    _merge(db_session, project, keeper, restricted)

    with owner_role(db_session):
        assert db_session.get(SiteModelEntityGeometry, geometry_id).entity_id == restricted_id
        assert db_session.get(SpatialFrameTransform, transform_id).child_entity_id == (
            restricted_id
        )
        model = db_session.get(SiteModelVersion, model_id)
        assert [(row.id, row.entity_id) for row in _presented_geometries(db_session, model)] == [
            (geometry_id, restricted_id)
        ]
        beliefs = current_frame_beliefs(db_session, model=model, as_of=datetime.now(timezone.utc))
        assert [(row.id, row.child_entity_id) for row in beliefs.transforms] == [
            (transform_id, restricted_id)
        ]
        entities = _snapshot_entities(db_session, model)
    assert "binding_id" not in entities[str(keeper_id)]["geometry"]
    assert entities[str(restricted_id)]["geometry"]["binding_id"] == str(geometry_id)
    assert entities[str(restricted_id)]["frame"]["transform_id"] == str(transform_id)
