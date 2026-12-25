"""Explicit encoder pins retain their own governed release during a default cutover."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from backend.models.base import utcnow
from backend.models.modeling.cards import ModelCardRevision
from backend.models.modeling.lifecycle import ModelAsset, ModelRelease, ModelVersion
from backend.models.modeling.serving import ModelDeployment, ModelServingProfile
from backend.modules.modeling.releases import release_model_version
from backend.modules.modeling.serving_intents import register_intent, require_serving_intent
from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
    _model_asset_embedder_for_contract,
)
from backend.modules.ontology.identity_resolution.entity_encoder_models import (
    default_ready_entity_encoder,
    ready_entity_encoder_for_deployment,
)
from backend.modules.permissions import add_member
from backend.tests.support.acting_person import acting_as, join_organization
from backend.tests.support.entity_encoder_access import native_person
from backend.tests.support.guest_access import define_dimension, restrict_record
from backend.tests.support.model_inference_fixtures import _seed_ready_deployment
from backend.tests.support.model_inference_fixtures import model_actor as model_actor

pytestmark = pytest.mark.integration


@pytest.fixture
def encoder_pair(db_session, project, admin_user):
    production = _seed_ready_deployment(
        db_session,
        project=project,
        actor=admin_user,
        runtime_kind="approved_custom",
        training_spec={"kind": "lodge_managed_import"},
        release_policy={
            "entity_encoder": {
                "enabled": True,
                "default": True,
                "channel": "production",
                "served_model_id": "reviewed-encoder",
            }
        },
    )
    model = db_session.get(ModelAsset, production.model_id)
    card = ModelCardRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_id=model.id,
        model_version_id=production.model_version_id,
        revision=1,
        review_status="approved",
        summary="Reviewed encoder for release binding tests",
        intended_uses=[],
        out_of_scope_uses=[],
        limitations=[],
        ethical_considerations=[],
        owners=[],
        tags=[],
        evidence_snapshot={},
        created_by=admin_user.id,
        approved_by=admin_user.id,
        approved_at=utcnow(),
    )
    db_session.add(card)
    release = release_model_version(
        db_session,
        model=model,
        version_id=production.model_version_id,
        channel="qualified",
        actor_id=admin_user.id,
    )
    clone = production.model_dump(exclude={"id", "created_at", "updated_at"})
    clone.update(
        model_release_id=release.id,
        channel="qualified",
        provider_app_name=f"lodge-md-{uuid.uuid4().hex[:20]}",
        serving_manifest_key=f"models/test/{uuid.uuid4()}/serving.json",
        serving_manifest_sha256="f" * 64,
    )
    qualified = ModelDeployment(**clone)
    db_session.add(qualified)
    db_session.flush()
    register_intent(db_session, qualified)
    db_session.commit()
    return SimpleNamespace(
        production=production,
        qualified=qualified,
        model=model,
        card=card,
        project=project,
    )


def _pinned(session, pair):
    return ready_entity_encoder_for_deployment(
        session, project_id=pair.project.id, deployment_id=pair.qualified.id
    )


def test_pin_and_embedding_namespace_survive_default_channel_changes(
    db_session, encoder_pair, admin_user
):
    pair = encoder_pair
    before = _pinned(db_session, pair)
    assert before is not None
    assert (
        default_ready_entity_encoder(db_session, project_id=pair.project.id).deployment_id
        == pair.production.id
    )
    for channel, expected in [("qualified", pair.qualified.id), ("production", pair.production.id)]:
        pair.model.release_policy = {
            **pair.model.release_policy,
            "entity_encoder": {**pair.model.release_policy["entity_encoder"], "channel": channel},
        }
        db_session.add(pair.model)
        db_session.commit()
        pinned = _pinned(db_session, pair)
        assert pinned == before
        selected = default_ready_entity_encoder(db_session, project_id=pair.project.id)
        assert selected.deployment_id == expected
        assert selected.embedding_version == before.embedding_version
        require_serving_intent(db_session, pair.qualified)
        with native_person(admin_user.id):
            configured = _model_asset_embedder_for_contract(
                db_session,
                config={
                    "embedding_project_id": str(pair.project.id),
                    "embedding_deployment_id": str(pair.qualified.id),
                },
                baked_version=before.embedding_version,
            )
        assert configured is not None and configured[1] == before.embedding_version


@pytest.mark.parametrize(
    "invalid",
    [
        "stopped",
        "superseded",
        "unapproved",
        "unreviewed",
        "disabled_profile",
        "disabled_encoder",
        "wrong_release",
        "wrong_version",
        "wrong_channel",
        "invalid_host",
    ],
)
def test_invalid_pinned_release_deployment_or_review_is_rejected(db_session, encoder_pair, invalid):
    pair = encoder_pair
    if invalid == "stopped":
        pair.qualified.status = "stopped"
    elif invalid == "superseded":
        db_session.get(ModelRelease, pair.qualified.model_release_id).superseded_at = utcnow()
    elif invalid == "unapproved":
        db_session.get(ModelVersion, pair.qualified.model_version_id).state = "retired"
    elif invalid == "unreviewed":
        pair.card.review_status = "in_review"
        db_session.flush()
    elif invalid == "disabled_profile":
        db_session.get(ModelServingProfile, pair.qualified.serving_profile_id).enabled = False
    elif invalid == "disabled_encoder":
        pair.model.release_policy = {"entity_encoder": {"enabled": False}}
    elif invalid == "wrong_release":
        pair.qualified.model_release_id = pair.production.model_release_id
    elif invalid == "wrong_version":
        pair.qualified.model_version_id = uuid.uuid4()
    elif invalid == "wrong_channel":
        pair.qualified.channel = "other"
    else:
        pair.qualified.provider_fqdn = "unapproved.example"
    # Invalid relationships must be refused even before the ORM could flush them.
    with db_session.no_autoflush:
        assert _pinned(db_session, pair) is None


def test_pin_cannot_be_retargeted_to_another_project_or_branch(db_session, encoder_pair):
    pair = encoder_pair
    assert (
        ready_entity_encoder_for_deployment(
            db_session, project_id=uuid.uuid4(), deployment_id=pair.qualified.id
        )
        is None
    )
    pair.qualified.project_branch_id = uuid.uuid4()
    with db_session.no_autoflush:
        assert _pinned(db_session, pair) is None


def test_pinned_encoder_requires_the_current_readers_original_source_access(
    db_session, encoder_pair, normal_user, project
):
    join_organization(db_session, normal_user, project.tenant_id)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    # An imported version's captured source is its model asset.
    source = encoder_pair.model.id
    project_id, deployment_id = project.id, encoder_pair.qualified.id
    sealing = define_dimension(db_session, project, "sealing", ["pii"])
    db_session.commit()
    with acting_as(normal_user, project.tenant_id):
        assert _pinned(db_session, encoder_pair).deployment_id == encoder_pair.qualified.id
    restrict_record(db_session, sealing, "model_assets", source, "pii")
    db_session.commit()
    with acting_as(normal_user, project.tenant_id):
        assert (
            ready_entity_encoder_for_deployment(
                db_session, project_id=project_id, deployment_id=deployment_id
            )
            is None
        )
