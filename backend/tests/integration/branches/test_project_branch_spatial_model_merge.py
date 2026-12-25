"""Site models and trained model versions a branch creates reach Main on merge.

Both are numbered per branch, so promotion has to append them after Main's
own versions instead of colliding with or reordering them.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.site_models import (
    SiteModelEntityGeometry,
    SiteModelVersion,
    SpatialFrameTransform,
)
from backend.models.knowledge.spatial_transform_reviews import SpatialFrameTransformReview
from backend.models.modeling.cards import ModelCardRevision
from backend.models.modeling.lifecycle import ModelAsset, ModelVersion
from backend.models.projects.projects import Project
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.scripts.repairs.repair_hidden_branch_rows import REVIEW_KIND, apply_plan, plan_branch
from backend.tests.integration.branches.branch_merge_helpers import commit_kinds, merge, new_branch

pytestmark = pytest.mark.integration


def _file(project: Project, name: str) -> FileAsset:
    return FileAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        filename=f"{name}.glb",
        content_type="model/gltf-binary",
        size_bytes=1,
        blob_key=f"tests/{uuid.uuid4().hex}.glb",
        content_hash="0" * 64,
    )


def _site_model(project: Project, facility: Entity, source: FileAsset, version: int) -> Any:
    return SiteModelVersion(
        tenant_id=project.tenant_id,
        project_id=project.id,
        facility_entity_id=facility.id,
        source_file_id=source.id,
        name="Plant scan",
        version=version,
        source_format="glb",
        status="ready",
        manifest={"root": "model.glb", "paths": ["model.glb"]},
        activated_at=datetime.now(timezone.utc),
    )


def _entity(project: Project, name: str) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="asset",
        canonical_name=name,
        source_locator={"row": name},
    )


def _all(session: Session, model: Any, *where: Any) -> list[Any]:
    return list(
        session.exec(
            select(model).where(*where).execution_options(include_all_project_branches=True)
        ).all()
    )


def test_site_model_version_merges_renumbered_with_its_children(
    db_session: Session, project: Project
) -> None:
    facility, pump = _entity(project, "Plant"), _entity(project, "Pump")
    main_source = _file(project, "main-scan")
    db_session.add_all([facility, pump, main_source])
    db_session.flush()
    db_session.add(_site_model(project, facility, main_source, 1))
    db_session.commit()
    branch = new_branch(db_session, project)
    # Main keeps scanning after the fork: version 2 exists only on Main.
    db_session.add(_site_model(project, facility, main_source, 2))
    db_session.commit()

    with project_branch_scope(branch.id):
        pump_copy = ensure_working_copy(
            db_session, pump, resource_kind="entity", display_name="Pump"
        )
        source = _file(project, "branch-scan")
        db_session.add(source)
        db_session.flush()
        model = _site_model(project, facility, source, 1)
        db_session.add(model)
        run = OntologyProjectionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="site_model",
            source_asset_id=model.id,
            projector_id="site-model-test",
            write_scope="site_model:test",
            status="succeeded",
        )
        db_session.add(run)
        db_session.flush()
        provenance = {"projection_run_id": run.id, "projector_id": "t", "write_scope": "t"}
        db_session.add(
            SiteModelEntityGeometry(
                tenant_id=project.tenant_id,
                project_id=project.id,
                site_model_id=model.id,
                entity_id=pump_copy.id,
                geometry_kind="box",
                width_m=1.0,
                depth_m=2.0,
                height_m=3.0,
                **provenance,
            )
        )
        placement = SpatialFrameTransform(
            tenant_id=project.tenant_id,
            project_id=project.id,
            site_model_id=model.id,
            child_entity_id=pump_copy.id,
            parent_entity_id=facility.id,
            x_m=1.0,
            y_m=0.0,
            z_m=0.0,
            **provenance,
        )
        db_session.add(placement)
        db_session.flush()
        db_session.add(
            SpatialFrameTransformReview(
                tenant_id=project.tenant_id,
                project_id=project.id,
                site_model_id=model.id,
                transform_id=placement.id,
                request_id=uuid.uuid4(),
                decision="accept",
                rationale="Matches the survey",
                evidence=[{"kind": "survey", "ref": "S-1"}],
            )
        )
        db_session.commit()
        model_id, run_id, source_id = model.id, run.id, source.id

    # Only the site model is committed: its source file comes with it, and
    # the uncommitted pump working copy resolves to Main's pump.
    commit_kinds(db_session, branch, {"site_model"})
    merge(db_session, branch)

    versions = _all(
        db_session, SiteModelVersion, SiteModelVersion.facility_entity_id == facility.id
    )
    by_id = {row.id: row for row in versions}
    promoted = by_id[model_id]
    assert promoted.project_branch_id is None
    assert sorted(row.version for row in versions) == [1, 2, 3]
    assert promoted.version == 3
    assert [row.id for row in versions if row.activated_at is not None] == [model_id]
    promoted_source = db_session.get(FileAsset, source_id)
    assert promoted_source is not None and promoted_source.project_branch_id is None
    [geometry] = _all(
        db_session, SiteModelEntityGeometry, SiteModelEntityGeometry.site_model_id == model_id
    )
    [transform] = _all(
        db_session, SpatialFrameTransform, SpatialFrameTransform.site_model_id == model_id
    )
    assert (geometry.project_branch_id, geometry.entity_id) == (None, pump.id)
    assert (transform.project_branch_id, transform.child_entity_id) == (None, pump.id)
    # The engineering decision on the transform travels with it.
    [review] = _all(
        db_session,
        SpatialFrameTransformReview,
        SpatialFrameTransformReview.transform_id == transform.id,
    )
    assert review.project_branch_id is None

    # A merge before reviews travelled left them on the branch; the repair
    # finds exactly that review and promotes it.
    db_session.connection().execute(
        text("UPDATE spatial_frame_transform_reviews SET project_branch_id = :b WHERE id = :r"),
        {"b": branch.id, "r": review.id},
    )
    db_session.commit()
    plan = plan_branch(db_session, branch)
    assert [(item.kind, item.resource_id) for item in plan] == [(REVIEW_KIND, review.id)]
    apply_plan(db_session, branch, plan)
    db_session.commit()
    db_session.refresh(review)
    assert review.project_branch_id is None
    projection_run = db_session.get(OntologyProjectionRun, run_id)
    assert projection_run is not None and projection_run.project_branch_id is None


def _model_version(project: Project, model_id: uuid.UUID, version: int) -> ModelVersion:
    return ModelVersion(
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_id=model_id,
        version=version,
        source_kind="managed_import",
        artifact_key=f"models/{model_id}/{version}",
        artifact_sha256="a" * 64,
        artifact_size_bytes=1,
        manifest_key="manifest",
        manifest_sha256="b" * 64,
        environment_lock_key="lock",
        environment_lock_sha256="c" * 64,
        input_schema={},
        output_schema={},
        metrics_summary={"accuracy": version / 10},
        created_by=project.owner_id,
    )


@pytest.mark.parametrize(
    "captured,tamper,invalid_proof",
    [(False, False, None), (True, False, None), (True, True, None)]
    + [(True, False, field) for field in ("signature", "lease", "transaction", "backend")],
)
def test_model_versions_trained_in_a_branch_append_after_mains(
    db_session: Session, project: Project, captured: bool, tamper: bool, invalid_proof, monkeypatch
) -> None:
    model = ModelAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Churn",
        task_type="classification",
        target_column="churned",
        input_schema={},
        output_schema={},
        training_spec={},
        release_policy={},
        created_by=project.owner_id,
        updated_by=project.owner_id,
    )
    db_session.add(model)
    db_session.flush()
    db_session.add(_model_version(project, model.id, 1))
    db_session.commit()
    branch = new_branch(db_session, project)

    with project_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session, model, resource_kind="model", display_name="Churn"
        )
        working.description = "retrained on 2026 data"
        working_id, branch_id = working.id, branch.id
        trained = _model_version(project, working_id, 1)
        db_session.add(trained)
        db_session.flush()
        if captured:
            from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
            from backend.core.middleware.tenant_context import tenant_scope
            from backend.models.access.users import User
            from backend.modules.modeling.snapshot_access import capture_version
            from backend.tests.support.guest_access import define_dimension, restrict_operation

            actor = db_session.get(User, project.owner_id)
            export_keys = define_dimension(db_session, project, "model-merge-export", ["allowed"])
            restrict_operation(db_session, export_keys, "model", working_id, "export", "allowed")
            with (
                tenant_scope(project.tenant_id),
                principal_scope(
                    AccessPrincipal(
                        "user",
                        str(actor.id),
                        system_admin=actor.is_admin and actor.tenant_id is None,
                    )
                ),
            ):
                capture_version(
                    db_session,
                    trained,
                    sources=[
                        {
                            "asset_kind": "model",
                            "asset_id": str(working.id),
                        }
                    ],
                )
        db_session.add(
            ModelCardRevision(
                tenant_id=project.tenant_id,
                project_id=project.id,
                model_id=working.id,
                model_version_id=trained.id,
                revision=1,
                summary="Retrained",
                intended_uses=[],
                out_of_scope_uses=[],
                limitations=[],
                ethical_considerations=[],
                owners=[],
                tags=[],
                evidence_snapshot={},
                created_by=project.owner_id,
            )
        )
        db_session.commit()
        trained_id = trained.id

    from backend.tests.support.database_roles import owner_role

    original_receipt = None
    if captured:
        with owner_role(db_session):
            original_receipt = db_session.scalar(
                text(
                    "SELECT to_jsonb(r) FROM lodge_private.model_snapshot_receipts r "
                    "WHERE subject_kind='version' AND subject_id=:id"
                ),
                {"id": trained_id},
            )
    commit_kinds(db_session, branch, {"model"})
    if invalid_proof:
        from sqlalchemy.exc import DBAPIError

        from backend.modules.modeling import history_promotion

        sign = history_promotion.sign_auth_assertion

        def changed_proof(audience, claims):
            changed = dict(claims)
            if invalid_proof == "lease":
                changed["lease"] = str(uuid.uuid4())
            elif invalid_proof == "transaction":
                changed["transaction"] = str(int(claims["transaction"]) + 1)
            elif invalid_proof == "backend":
                changed["backend"] += 1
            proof, signature = sign(audience, changed)
            return proof, signature if invalid_proof != "signature" else "0" * len(signature)

        monkeypatch.setattr(history_promotion, "sign_auth_assertion", changed_proof)
        with pytest.raises(DBAPIError) as denied:
            merge(db_session, branch)
        assert denied.value.orig.pgcode == "42501"
        with owner_role(db_session):
            assert (
                db_session.scalar(
                    text(
                        "SELECT to_jsonb(r) FROM lodge_private.model_snapshot_receipts r "
                        "WHERE subject_kind='version' AND subject_id=:id"
                    ),
                    {"id": trained_id},
                )
                == original_receipt
            )
        return
    if tamper:
        from sqlalchemy.exc import DBAPIError

        from backend.modules.project_branches import merge_model_versions as promotion

        original_append = promotion._append_after_main

        def changed_content(session, row_type, number, **kwargs):
            original_append(session, row_type, number, **kwargs)
            if row_type is ModelVersion:
                session.get(ModelVersion, trained_id).artifact_sha256 = "f" * 64
                session.flush()

        monkeypatch.setattr(promotion, "_append_after_main", changed_content)
        with pytest.raises(DBAPIError, match="changed original content") as denied:
            merge(db_session, branch)
        assert denied.value.orig.pgcode == "42501"
        with owner_role(db_session), project_branch_scope(branch_id):
            db_session.refresh(trained)
            assert trained.artifact_sha256 == "a" * 64
        with owner_role(db_session):
            assert (
                db_session.scalar(
                    text(
                        "SELECT to_jsonb(r) FROM lodge_private.model_snapshot_receipts r "
                        "WHERE subject_kind='version' AND subject_id=:id"
                    ),
                    {"id": trained_id},
                )
                == original_receipt
            )
        return
    merge(db_session, branch)

    versions = _all(
        db_session,
        ModelVersion,
        ModelVersion.model_id == model.id,
        col(ModelVersion.project_branch_id).is_(None),
    )
    assert sorted((row.version, row.id == trained_id) for row in versions) == [
        (1, False),
        (2, True),
    ]
    [card] = _all(db_session, ModelCardRevision, ModelCardRevision.model_version_id == trained_id)
    assert (card.model_id, card.project_branch_id) == (model.id, None)
    db_session.refresh(model)
    assert model.description == "retrained on 2026 data"

    if captured:
        from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
        from backend.core.middleware.tenant_context import tenant_scope
        from backend.modules.modeling.snapshot_access import require_version

        with (
            tenant_scope(project.tenant_id),
            principal_scope(
                AccessPrincipal(
                    "user",
                    str(actor.id),
                    system_admin=actor.is_admin and actor.tenant_id is None,
                )
            ),
        ):
            promoted = db_session.get(ModelVersion, trained_id)
            assert require_version(db_session, promoted)["captured"] is True
            from fastapi import HTTPException

            with pytest.raises(HTTPException) as export_denied:
                require_version(db_session, promoted, operation="export")
            assert export_denied.value.status_code == 403
            from backend.tests.support.guest_access import grant_principal

            grant_principal(
                db_session, export_keys, AccessPrincipal("user", str(actor.id)), "allowed"
            )
            assert require_version(db_session, promoted, operation="export")["captured"] is True
        with owner_role(db_session):
            audit = db_session.execute(
                text(
                    "SELECT original_receipt,original_row,finished_at "
                    "FROM lodge_private.model_history_promotions WHERE subject_kind='version' "
                    "AND subject_id=:id"
                ),
                {"id": trained_id},
            ).one()
            assert audit.original_receipt == original_receipt
            assert original_receipt["export_tuples"]
            assert audit.original_row["model_id"] == str(working_id)
            assert audit.original_row["project_branch_id"] == str(branch_id)
            assert audit.finished_at is not None
        from sqlalchemy.exc import DBAPIError

        with pytest.raises(DBAPIError) as private, db_session.begin_nested():
            db_session.execute(text("SELECT * FROM lodge_private.model_history_promotions"))
        assert private.value.orig.pgcode == "42501"
