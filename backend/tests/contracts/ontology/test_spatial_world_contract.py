"""Sacred contracts for ontology-owned geometry and spatial frame writes."""

from __future__ import annotations

import inspect

import pytest

from backend.config import external_tasks as config_external_tasks
from backend.api.network import site_model_beliefs
from backend.core.ops.tasks.ontology import engineering_verification_refresh
from backend.models.knowledge.engineering_verification_dispositions import (
    EngineeringVerificationDisposition,
)
from backend.models.knowledge.engineering_verification_refresh import (
    EngineeringVerificationRefreshState,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import (
    SiteModelEntityGeometry,
    SpatialFrameTransform,
    SpatialObservationEvidence,
    SpatialWorldSnapshot,
)
from backend.models.knowledge.spatial_transform_reviews import SpatialFrameTransformReview
from backend.modules.ontology.operations import (
    external_task_artifacts,
    external_task_completion,
    external_task_context,
    external_task_outputs,
    external_task_protocol,
    external_task_reconstruction,
    external_task_verification,
    external_task_verification_dispositions,
    external_task_verification_refresh,
    external_task_world_assets,
    external_task_world_inputs,
    resource_task,
    resource_task_external,
    resource_task_spatial_selection,
)
from backend.modules.ontology.operations.resource_task_external import execute_external_task
from backend.modules.ontology.operations.resource_task_spatial import (
    execute_spatial_simulation,
)
from backend.modules.ontology.spatial import beliefs, constraints
from backend.modules.ontology.spatial.geometry import bind_glb_geometry, ensure_box_geometry
from backend.modules.ontology.spatial.placements import set_frame_transform
from backend.modules.ontology.spatial.snapshots import (
    SPATIAL_WORLD_SNAPSHOT_SCHEMA_VERSION,
    capture_spatial_world_snapshot,
)
from backend.modules.ontology.spatial.transform_reviews import append_transform_review
from backend.modules.ontology.spatial.uncertainty import compose_uncertainty

pytestmark = pytest.mark.unit


PROJECTION_COLUMNS = {
    "tenant_id",
    "project_id",
    "project_branch_id",
    "projection_run_id",
    "projector_id",
    "write_scope",
    "confidence",
    "review_status",
}

SPATIAL_OBSERVATION_CLAIM_COLUMNS = {
    "source_locator",
    "claim_fingerprint",
    "observed_at",
    "confidence",
    "review_status",
}


def test_spatial_primitives_are_branch_scoped_projections() -> None:
    for model in (SiteModelEntityGeometry, SpatialFrameTransform):
        assert PROJECTION_COLUMNS <= set(model.__table__.columns.keys())


def test_spatial_observations_are_distinct_auditable_claims() -> None:
    assert SPATIAL_OBSERVATION_CLAIM_COLUMNS <= set(SpatialFrameTransform.__table__.columns.keys())
    indexes = {index.name: index for index in SpatialFrameTransform.__table__.indexes}
    observation_index = indexes["uq_spatial_frame_transform_observation"]
    assert [column.name for column in observation_index.columns] == [
        "site_model_id",
        "child_entity_id",
        "claim_fingerprint",
        "project_branch_id",
    ]
    assert observation_index.dialect_options["postgresql"]["where"] is not None


def test_transform_uncertainty_is_claim_owned_and_propagated_without_scalar_substitution() -> None:
    assert "uncertainty" in SpatialFrameTransform.__table__.columns
    source = inspect.getsource(compose_uncertainty)
    assert "adjoint" in source
    assert "parent.distribution != child.distribution" in source
    assert "confidence" not in source


def test_spatial_transform_reviews_are_separate_append_only_decisions() -> None:
    columns = set(SpatialFrameTransformReview.__table__.columns.keys())
    assert {
        "transform_id",
        "request_id",
        "decision",
        "rationale",
        "evidence",
        "reviewer_id",
        "decided_at",
    } <= columns
    transform_target = next(iter(SpatialFrameTransformReview.__table__.c.transform_id.foreign_keys))
    assert transform_target.target_fullname == "spatial_frame_transforms.id"
    write_source = inspect.getsource(append_transform_review)
    assert "session.add(review)" in write_source
    assert "session.delete(" not in write_source
    assert ".update(" not in write_source
    assert "transform.review_status =" not in write_source


def test_ambiguous_spatial_evidence_is_separate_from_resolved_transforms() -> None:
    assert "resolved_entity_id" in SpatialObservationEvidence.__table__.columns
    assert "identity_candidates" in SpatialObservationEvidence.__table__.columns
    assert "source_locator" in SpatialObservationEvidence.__table__.columns
    assert "claim_fingerprint" in SpatialObservationEvidence.__table__.columns
    assert "payload_hash" in SpatialObservationEvidence.__table__.columns
    assert "identity_candidates" not in SpatialFrameTransform.__table__.columns


def test_spatial_write_boundaries_require_projection_envelopes() -> None:
    for function in (ensure_box_geometry, bind_glb_geometry, set_frame_transform):
        parameter = inspect.signature(function).parameters["projection_envelope"]
        assert parameter.default is inspect.Parameter.empty
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY


def test_entities_do_not_embed_render_geometry_or_frame_pose_columns() -> None:
    forbidden = {
        "geometry",
        "geometry_kind",
        "position",
        "orientation",
        "parent_frame_id",
        "spatial_frame_id",
    }
    assert forbidden.isdisjoint(Entity.__table__.columns.keys())


def test_spatial_foreign_keys_bind_geometry_and_frames_to_ontology_entities() -> None:
    geometry_target = next(iter(SiteModelEntityGeometry.__table__.c.entity_id.foreign_keys))
    child_target = next(iter(SpatialFrameTransform.__table__.c.child_entity_id.foreign_keys))
    parent_target = next(iter(SpatialFrameTransform.__table__.c.parent_entity_id.foreign_keys))

    assert geometry_target.target_fullname == "entities.id"
    assert child_target.target_fullname == "entities.id"
    assert parent_target.target_fullname == "entities.id"


def test_world_snapshots_capture_site_models_without_definition_entities() -> None:
    site_model_target = next(iter(SpatialWorldSnapshot.__table__.c.site_model_id.foreign_keys))
    assert site_model_target.target_fullname == "site_model_versions.id"
    assert "model_definition_id" not in SpatialWorldSnapshot.__table__.columns
    assert "instance_of_model" not in Entity.__table__.columns
    assert inspect.signature(capture_spatial_world_snapshot).parameters["model"].kind is (
        inspect.Parameter.KEYWORD_ONLY
    )


def test_current_spatial_beliefs_are_auditable_derived_snapshot_state() -> None:
    source = inspect.getsource(beliefs.current_frame_beliefs)
    module_source = inspect.getsource(beliefs)
    snapshot_source = inspect.getsource(capture_spatial_world_snapshot)

    assert SPATIAL_WORLD_SNAPSHOT_SCHEMA_VERSION == 9
    assert "recent_frame_transform_claims(" in source
    assert "session.add(" not in module_source
    assert "current_frame_beliefs(" in snapshot_source
    assert "audit_by_entity" in snapshot_source


def test_physical_constraints_are_ontology_relationship_semantics() -> None:
    source = inspect.getsource(constraints.evaluate_spatial_constraints)
    module_source = inspect.getsource(constraints)
    snapshot_source = inspect.getsource(capture_spatial_world_snapshot)

    assert 'get("spatial_constraint")' in source
    assert "relationship.relationship_type ==" not in module_source
    assert "session.add(" not in module_source
    assert "evaluate_spatial_constraints(" in snapshot_source
    assert "evaluate_candidate_constraints(" in snapshot_source
    assert "session.add(" not in inspect.getsource(constraints.evaluate_candidate_constraints)


def test_spatial_belief_inspection_reuses_the_snapshot_read_model_without_writes() -> None:
    source = inspect.getsource(site_model_beliefs)

    assert "current_frame_beliefs(" in source
    assert "evaluate_spatial_constraints(" in source
    assert "evaluate_candidate_constraints(" in source
    assert "active_spatial_relationships(" in source
    assert "hidden_ids(" in source
    assert "AssetKind.ENTITY" in source
    assert "AssetKind.RELATIONSHIP" in source
    assert "policy_denied" not in source
    assert "session.add(" not in source
    assert "session.commit(" not in source


def test_spatial_simulation_consumes_roles_and_a_verified_world_snapshot() -> None:
    parameters = inspect.signature(execute_spatial_simulation).parameters
    assert "roles" in parameters
    assert "resource" not in parameters
    assert "item" not in parameters
    assert "destination" not in parameters
    source = inspect.getsource(execute_spatial_simulation)
    assert "capture_spatial_world_snapshot(" in source
    assert "verify_spatial_world_snapshot(" in source


def test_candidate_selection_is_append_only_and_snapshot_governed() -> None:
    source = inspect.getsource(resource_task_spatial_selection)

    assert source.count("capture_spatial_world_snapshot(") == 2
    assert source.count("verify_spatial_world_snapshot(") == 2
    assert "REVIEW_STATUS_MANUAL_ASSERTED" in source
    assert "set_frame_transform(" in source
    assert "session.delete(" not in source
    assert ".update(" not in source


def test_external_tasks_use_the_same_role_and_snapshot_contract() -> None:
    parameters = inspect.signature(execute_external_task).parameters
    assert "roles" in parameters
    assert "resource" not in parameters
    assert "target" not in parameters
    source = inspect.getsource(execute_external_task)
    assert "capture_spatial_world_snapshot(" not in source
    snapshot_source = inspect.getsource(external_task_context._resolve_world_snapshot)
    assert "capture_spatial_world_snapshot(" in snapshot_source
    assert "verify_spatial_world_snapshot(" in snapshot_source
    assert "resolve_external_task_context(" in source
    assert "upload_complete_world_inputs(" in source


def test_external_task_inputs_use_governed_files_and_project_policy() -> None:
    execution_source = inspect.getsource(execute_external_task)
    policy_source = inspect.getsource(external_task_artifacts.enforce_input_artifact_policy)
    assert "resolve_input_artifacts(" in execution_source
    assert "enforce_input_artifact_policy(" in execution_source
    assert "enforce_world_snapshot_policy(" in execution_source
    assert "allowed_entities = world_snapshot_entity_ids(snapshot)" in execution_source
    assert "allowed_frames = allowed_entities" in execution_source
    assert "enforce_project_policy(" in policy_source
    assert "ProjectPolicyOperation.ASSET_READ_CONTENT" in policy_source
    assert "artifact.file.id" in policy_source
    snapshot_policy_source = inspect.getsource(
        external_task_world_inputs.enforce_world_snapshot_policy
    )
    project_policy_source = inspect.getsource(external_task_world_inputs.enforce_world_asset_read)
    assert "ProjectPolicyOperation.ASSET_READ_CONTENT" in project_policy_source
    # The run's principal must currently read every frozen record and every
    # protected value in it; any hidden record or withheld value refuses the
    # whole snapshot.
    assert "hidden_ids(" in snapshot_policy_source
    assert "withheld_record_ids(" in snapshot_policy_source
    assert "run_authorizing_capabilities(" not in snapshot_policy_source
    snapshot_source = inspect.getsource(external_task_world_inputs.upload_world_snapshot)
    assert "serialize_spatial_world_snapshot(" in snapshot_source
    assert "verify_spatial_world_snapshot(" in snapshot_source
    asset_source = inspect.getsource(external_task_world_assets.upload_world_assets)
    assert "_resolve_world_asset_files(" in asset_source
    assert "_enforce_world_asset_policy(" in asset_source


def test_external_task_outputs_become_governed_files() -> None:
    completion_source = inspect.getsource(external_task_completion.complete_external_task)
    output_source = inspect.getsource(external_task_outputs.materialize_output_artifacts)
    assert "materialize_output_artifacts(" in completion_source
    assert completion_source.index("materialize_output_artifacts(") < completion_source.index(
        "spatial_outcome_result("
    )
    assert "create_verified_stream_file_asset(" in output_source
    assert "ProjectPolicyOperation.ASSET_WRITE_CONTENT" in output_source
    assert "source_operation_run_id" in output_source
    assert "external_artifact_name" in output_source


def test_external_reconstruction_publication_is_owned_by_the_operation_transaction() -> None:
    completion_source = inspect.getsource(external_task_completion.complete_external_task)
    projection_source = inspect.getsource(
        external_task_reconstruction.project_external_reconstruction
    )
    task_source = inspect.getsource(resource_task.execute_resource_task)
    rollback_source = inspect.getsource(resource_task._reload_task_after_rollback)
    assert "project_external_reconstruction(" in completion_source
    assert "projection_source_file_id=proposal_file.id" in projection_source
    assert "commit=False" in projection_source
    assert "_reload_task_after_rollback(" in task_source
    assert "session.rollback()" in rollback_source


def test_verification_pass_is_evidence_and_never_automatic_closure() -> None:
    assessment_source = inspect.getsource(external_task_verification.build_verification_assessment)
    assert '"decision_effect": "evidence_only"' in assessment_source
    assert '"status": "requires_human_disposition"' in assessment_source
    assert '"automatic": False' in assessment_source
    assert "create_relationship" not in assessment_source
    assert "record_state_transition" not in assessment_source


def test_verification_dispositions_are_separate_append_only_human_decisions() -> None:
    columns = set(EngineeringVerificationDisposition.__table__.columns.keys())
    assert {
        "operation_run_id",
        "criterion_id",
        "request_id",
        "assessment_sha256",
        "decision",
        "rationale",
        "closures",
        "authority",
        "reviewer_id",
        "decided_at",
    } <= columns
    write_source = inspect.getsource(
        external_task_verification_dispositions.append_verification_disposition
    )
    assert "session.add(row)" in write_source
    assert "session.delete(" not in write_source
    assert ".update(" not in write_source
    assert "operation.run.approve" not in write_source
    assert 'authority.get("principal_kind") != "user"' in write_source
    assert 'authority.get("authentication") != "interactive_session"' in write_source
    closure_source = inspect.getsource(external_task_verification_dispositions._closures)
    assert 'decision != "accept"' in closure_source
    assert "only hazards bound to the criterion can be closed" in closure_source


def test_verification_refresh_is_durable_but_cannot_approve_or_reassess() -> None:
    columns = set(EngineeringVerificationRefreshState.__table__.columns.keys())
    assert {
        "operation_run_id",
        "assessment_sha256",
        "refresh_fingerprint",
        "last_event_fingerprint",
        "status",
        "reasons",
        "checked_at",
        "next_check_at",
    } <= columns
    source = "\n".join(
        (
            inspect.getsource(external_task_verification_refresh),
            inspect.getsource(engineering_verification_refresh),
        )
    )
    assert "approve_operation_run" not in source
    assert "build_verification_assessment" not in source
    assert '"automatic_reassessment": False' in source
    assert '"automatic_approval": False' in source


def test_external_task_product_contract_is_simulator_agnostic() -> None:
    source = "\n".join(
        (
            inspect.getsource(config_external_tasks),
            inspect.getsource(external_task_artifacts),
            inspect.getsource(external_task_completion),
            inspect.getsource(external_task_context),
            inspect.getsource(external_task_outputs),
            inspect.getsource(external_task_protocol),
            inspect.getsource(external_task_reconstruction),
            inspect.getsource(external_task_verification),
            inspect.getsource(external_task_verification_dispositions),
            inspect.getsource(external_task_verification_refresh),
            inspect.getsource(engineering_verification_refresh),
            inspect.getsource(external_task_world_assets),
            inspect.getsource(external_task_world_inputs),
            inspect.getsource(resource_task_external),
        )
    ).lower()
    for integration_term in (
        "isaac",
        "franka",
        "drawer",
        "kitchen",
        "scene_id",
        "simulator_bridge",
        "hidden_ground_truth",
    ):
        assert integration_term not in source
