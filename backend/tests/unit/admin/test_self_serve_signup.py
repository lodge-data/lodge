"""Self-serve signup intake, readiness, and managed provisioning of a legacy request."""

from __future__ import annotations

import hashlib
import json
from urllib.parse import parse_qs, urlparse

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_geo_positions import EntityGeoPosition
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tenants.tenants import Tenant
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.thumbnails import WorkspaceThumbnail
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.ontology.operations import create_operation_run, execute_operation_run
from backend.modules.tenants.self_serve import (
    CURRENT_TERMS_VERSION,
    IDEA_MAX_LENGTH,
    SelfServeSignupError,
    SelfServeUnavailableError,
    assert_self_serve_ready,
    normalize_email,
    normalize_idea,
    pending_signup_for_token,
)
from backend.modules.tenants.self_serve_managed import accept_and_provision
from backend.modules.tenants.self_serve_starter import (
    load_starter_definition,
    provision_operations_starter,
)
from backend.modules.tenants.settings import parse_settings
from backend.tests.support.self_serve_operation_assertions import assert_recovery_route_round_trip
from backend.tests.support.self_serve_signup import (
    ACCEPTING_ADMIN_EMAIL,
    ACCEPTING_ADMIN_ID,
    configure_operations_starter,
    configure_self_serve_signup,
    legacy_verified_request,
    register_accepting_admin,
    request_signup,
    signup_tenants,
)

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("native_scratch_for_small_tests")]


def test_signup_accepts_any_email_domain_and_refuses_a_malformed_one() -> None:
    for email in ("alex@gmail.com", "Alex@Proton.me", "alex@northstar.example"):
        normalized, domain = normalize_email(email)
        assert normalized == email.lower() and domain == email.lower().split("@")[1]
    with pytest.raises(SelfServeSignupError, match="valid email"):
        normalize_email("not-an-email")


def test_the_idea_is_optional_but_must_be_actionable_when_given() -> None:
    assert normalize_idea(None) == ""
    assert normalize_idea("   ") == ""
    assert normalize_idea("  Track open purchase orders daily.  ") == (
        "Track open purchase orders daily."
    )
    assert normalize_idea("x" * IDEA_MAX_LENGTH) == "x" * IDEA_MAX_LENGTH
    with pytest.raises(SelfServeSignupError, match="at least 20 characters"):
        normalize_idea("Too short.")
    with pytest.raises(SelfServeSignupError, match="at most 3900 characters"):
        normalize_idea("x" * (IDEA_MAX_LENGTH + 1))


def test_free_signup_needs_no_stripe(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    configure_self_serve_signup(monkeypatch)
    for setting in ("stripe_secret_key", "stripe_webhook_secret", "stripe_price_starter_month"):
        monkeypatch.setattr(settings, setting, "")

    assert_self_serve_ready(db_session)


@pytest.mark.parametrize(
    ("setting", "message"),
    [
        ("realtime_service_token", "LODGE_REALTIME_SERVICE_TOKEN"),
        ("platform_email_api_key", "platform email"),
        ("frontend_url", "LODGE_FRONTEND_URL"),
    ],
)
def test_signup_is_unavailable_until_every_dependency_is_configured(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, setting: str, message: str
) -> None:
    configure_self_serve_signup(monkeypatch)
    assert_self_serve_ready(db_session)
    monkeypatch.setattr(settings, setting, "")

    with pytest.raises(SelfServeUnavailableError, match=message):
        assert_self_serve_ready(db_session)


def test_signup_stores_the_request_and_names_the_organization_after_the_person(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_self_serve_signup(monkeypatch)

    signup, token = request_signup(db_session, email="Sam@Gmail.com", display_name=" Sam Rivera ")

    assert signup.email == "sam@gmail.com"
    assert signup.display_name == "Sam Rivera"
    assert signup.company == "Sam Rivera's organization"
    assert signup.terms_version == CURRENT_TERMS_VERSION == "2026-12-13"
    assert signup.status == "pending"
    # No plan on the link: the Growth trial, like every "Start building" signup.
    assert (signup.plan, signup.billing_interval) == ("growth", "month")
    assert signup.intended_workflow.startswith("Monitor supplier delays")
    assert pending_signup_for_token(db_session, token).id == signup.id


def test_signup_without_a_name_or_an_idea_is_stored_for_the_verification_page(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_self_serve_signup(monkeypatch)

    signup, _ = request_signup(db_session, display_name=None, idea=None)

    assert (signup.display_name, signup.company, signup.intended_workflow) == ("", "", "")


def test_resubmitting_a_legacy_verified_request_restarts_it_with_a_new_link(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_self_serve_signup(monkeypatch)
    legacy = legacy_verified_request(db_session)

    signup, token = request_signup(db_session)

    assert signup.id == legacy.id
    assert signup.status == "pending"
    assert signup.verified_at is None
    assert pending_signup_for_token(db_session, token).id == legacy.id


def test_resubmitting_a_finished_signup_gets_the_generic_answer(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_self_serve_signup(monkeypatch)
    signup, _ = request_signup(db_session)
    signup.status = "provisioned"
    db_session.add(signup)
    db_session.commit()

    with pytest.raises(SelfServeSignupError, match="If this email can sign up"):
        request_signup(db_session)


def test_signup_rejects_outdated_terms_version(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure_self_serve_signup(monkeypatch)

    with pytest.raises(SelfServeSignupError, match="current Terms of Service"):
        request_signup(db_session, terms_version="2026-12-12")


def test_only_accepted_verified_signup_provisions_a_standard_empty_organization(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    session_factory,
) -> None:
    configure_self_serve_signup(monkeypatch)
    configure_operations_starter(monkeypatch, session_factory)
    register_accepting_admin(db_session)
    signup = legacy_verified_request(db_session)

    assert signup.status == "verified"
    assert signup.verified_at is not None
    assert db_session.exec(signup_tenants()).first() is None
    assert db_session.exec(select(User).where(User.email == signup.email)).first() is None
    assert db_session.exec(select(Project)).first() is None

    _, _, setup_path, _ = accept_and_provision(
        db_session,
        signup_id=signup.id,
        accepted_by_user_id=ACCEPTING_ADMIN_ID,
        accepted_by_email=ACCEPTING_ADMIN_EMAIL,
    )
    db_session.refresh(signup)

    assert setup_path.startswith("/set-password?token=")
    assert signup.status == "provisioned"
    assert signup.accepted_at is not None
    assert signup.accepted_by_user_id == ACCEPTING_ADMIN_ID
    assert signup.accepted_by_email == ACCEPTING_ADMIN_EMAIL
    assert signup.terms_version == CURRENT_TERMS_VERSION
    assert signup.tenant_id and signup.user_id and signup.project_id

    tenant = db_session.get(Tenant, signup.tenant_id)
    assert tenant is not None
    assert tenant.name == "Alex Morgan's organization"
    assert tenant.settings_json["description"] == (
        "Managed organization for Alex Morgan's organization."
    )
    # A managed (operator-accepted) organization starts on a small AI allowance
    # and the deployment's resource defaults, with no Stripe billing.
    assert tenant.plan == "enterprise"
    assert tenant.billing_state == "active"
    policy = parse_settings(tenant.settings_json)
    assert policy.max_projects is None and policy.resources is None
    assert policy.ai_funding.included_monthly_usd == 25
    assert policy.ai_funding.after_allowance == "pause"
    assert tenant.stripe_customer_id is None and tenant.card_fingerprint is None
    assert tenant.stripe_subscription_id is None

    user = db_session.get(User, signup.user_id)
    project = db_session.get(Project, signup.project_id)
    assert user is not None and user.email_verified_at is not None
    assert project is not None and project.tenant_id == tenant.id
    assert project.name == "First project"
    assert project.egress_allowed_hosts is None
    assert (
        db_session.exec(select(DataTable).where(DataTable.project_id == project.id)).first() is None
    )
    assert (
        db_session.exec(select(AppWorkspace).where(AppWorkspace.project_id == project.id)).first()
        is None
    )
    query = parse_qs(urlparse(setup_path).query)
    # First login opens the setup checklist, where the product tour starts.
    assert query["next"] == [f"/projects/{project.id}/welcome"]

    # The downloadable tutorial's expected result remains executable through
    # normal Lodge services, but signup no longer creates it for the user.
    provision_operations_starter(
        db_session,
        project=project,
        actor_id=user.id,
        definition=load_starter_definition(),
    )

    tables = list(
        db_session.exec(select(DataTable).where(DataTable.project_id == project.id)).all()
    )
    assert {table.display_name: table.row_count for table in tables} == {
        "Delivery exceptions": 8,
        "Facilities": 3,
        "Shipments": 8,
        "Suppliers": 4,
    }
    assert all(table.live_transaction_id is not None for table in tables)

    entity_types = list(
        db_session.exec(
            select(EntityTypeDefinition).where(EntityTypeDefinition.project_id == project.id)
        ).all()
    )
    assert {(item.name, item.stratum) for item in entity_types} == {
        ("delivery_exception", "operational"),
        ("facility", "world"),
        ("shipment", "world"),
        ("supplier", "world"),
    }
    shipment_type = next(item for item in entity_types if item.name == "shipment")
    assert shipment_type.geo_binding == {
        "kind": "lat_lon",
        "lat_property": "last_known_latitude",
        "lon_property": "last_known_longitude",
    }
    relationship_types = list(
        db_session.exec(
            select(RelationshipTypeDefinition).where(
                RelationshipTypeDefinition.project_id == project.id
            )
        ).all()
    )
    assert {item.name for item in relationship_types} == {
        "impacts_facility",
        "raised_by_supplier",
        "tracks_shipment",
    }

    entities = list(db_session.exec(select(Entity).where(Entity.project_id == project.id)).all())
    assert len(entities) == 23
    assert {item.entity_type for item in entities} == {
        "delivery_exception",
        "facility",
        "shipment",
        "supplier",
    }
    critical_route = next(
        item for item in entities if item.properties.get("exception_id") == "EXC-1042"
    )
    assert critical_route.properties["alert_kind"] == "Production stop risk"
    assert critical_route.properties["route_eta_hours"] == 18
    assert critical_route.properties["geometry_source"] == (
        "OSRM full road geometry · original carrier route"
    )
    assert len(critical_route.properties["route_geometry"].split("|")) == 10028
    assert critical_route.properties["baseline_route"]["provider"] == "OSRM"
    assert critical_route.properties["baseline_route"]["road_backed"] is True
    assert critical_route.properties["planned_route"] == critical_route.properties["baseline_route"]
    assert len(critical_route.properties["recovery_route"]["geometry"]["coordinates"]) == 11826
    recovery_coordinates = critical_route.properties["recovery_route"]["geometry"]["coordinates"]
    assert (
        hashlib.sha256(json.dumps(recovery_coordinates, separators=(",", ":")).encode()).hexdigest()
        == "0507d3c572e9c82548fff5c7fd88d00987e792641dfbe016bfb74f33590c5447"
    )
    assert [stop["name"] for stop in critical_route.properties["recovery_route"]["stops"]] == [
        "Phoenix recovery-carrier transfer",
        "El Paso cross-dock",
        "Austin Assembly",
    ]
    positions = list(
        db_session.exec(
            select(EntityGeoPosition).where(EntityGeoPosition.project_id == project.id)
        ).all()
    )
    assert len(positions) == 8
    critical_shipment = next(
        item for item in entities if item.properties.get("shipment_id") == "SHP-1042"
    )
    assert critical_shipment.properties["map_status"] == "at_risk"
    assert critical_shipment.properties["planned_route"]["provider"] == "OSRM"
    critical_position = next(item for item in positions if item.entity_id == critical_shipment.id)
    assert (critical_position.lon, critical_position.lat) == (-111.6513, 35.1983)
    assert critical_position.placement_status == "placed"
    relationships = list(
        db_session.exec(
            select(EntityRelationship).where(EntityRelationship.project_id == project.id)
        ).all()
    )
    assert len(relationships) == 24
    assert {item.relationship_type for item in relationships} == {
        "impacts_facility",
        "raised_by_supplier",
        "tracks_shipment",
    }

    mappings = list(
        db_session.exec(
            select(TabularOntologyMapping).where(TabularOntologyMapping.project_id == project.id)
        ).all()
    )
    runs = list(
        db_session.exec(
            select(TabularOntologyMaterializationRun).where(
                TabularOntologyMaterializationRun.project_id == project.id
            )
        ).all()
    )
    assert len(mappings) == 4
    assert [run.status for run in runs] == ["completed"] * 4

    object_states = list(
        db_session.exec(
            select(OntologyObjectState).where(OntologyObjectState.project_id == project.id)
        ).all()
    )
    assert len(object_states) == 16
    assert {state.state for state in object_states} == {"at_risk", "new"}
    operations = list(
        db_session.exec(
            select(OntologyOperationTypeDefinition).where(
                OntologyOperationTypeDefinition.project_id == project.id
            )
        ).all()
    )
    assert {operation.name for operation in operations} == {
        "dispatch_recovery_route",
        "reopen_exception",
        "resolve_exception",
        "restore_original_route",
    }
    reroute_operation = next(
        operation for operation in operations if operation.name == "dispatch_recovery_route"
    )
    assert reroute_operation.parameter_schema == {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    }
    assert reroute_operation.effect_schema["effects"][1]["properties"]["planned_route"] == {
        "target_property": "recovery_route"
    }
    assert reroute_operation.adapter_config["map_anchor_entity_id"] == str(critical_shipment.id)
    assert reroute_operation.adapter_config["plan_entity_id"] == str(critical_route.id)
    reroute_course = reroute_operation.adapter_config["course_of_action"]
    assert reroute_course["route_source"] == "osrm"
    assert reroute_course["route_kind"] == "alternative"
    assert len(reroute_course["route"]) == 11_826
    assert_recovery_route_round_trip(
        db_session,
        exception=critical_route,
        shipment=critical_shipment,
        operations=operations,
        actor=user,
    )
    resolve_operation = next(
        operation for operation in operations if operation.name == "resolve_exception"
    )
    assert resolve_operation.display_name == "Resolve alert"
    assert resolve_operation.allowed_source_states == ["new", "investigating"]
    assert resolve_operation.effect_schema["effects"][1] == {
        "kind": "update_entity_state",
        "entity_ref": "linked:tracks_shipment",
        "state": "cleared",
        "properties": {"map_status": "cleared"},
    }
    run = create_operation_run(
        db_session,
        operation_type=resolve_operation,
        target_entity=critical_route,
        parameters={},
        actor_id=user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.flush()
    db_session.refresh(critical_shipment)
    shipment_state = db_session.exec(
        select(OntologyObjectState).where(OntologyObjectState.entity_id == critical_shipment.id)
    ).one()
    assert run.status == "succeeded"
    assert shipment_state.state == "cleared"
    assert critical_shipment.properties["map_status"] == "cleared"

    app = db_session.exec(select(AppWorkspace).where(AppWorkspace.project_id == project.id)).one()
    assert app.name == "Logistics Control"
    assert {"src/App.tsx", "src/main.tsx", "src/styles.css"} <= app.source_files.keys()
    assert "EmbeddedNetworkPane" in app.source_files["src/App.tsx"]
    assert 'view: "geographic"' in app.source_files["src/App.tsx"]
    assert 'entity_types: ["shipment"]' in app.source_files["src/App.tsx"]
    assert "refresh_live: true" in app.source_files["src/App.tsx"]
    assert "Resolve alert" in app.source_files["src/App.tsx"]
    assert "Reroute via El Paso" in app.source_files["src/App.tsx"]
    thumbnail = db_session.exec(
        select(WorkspaceThumbnail).where(WorkspaceThumbnail.workspace_id == app.id)
    ).one()
    assert (thumbnail.width, thumbnail.height, thumbnail.content_type) == (
        1142,
        633,
        "image/png",
    )
    with tenant_scope(tenant.id):
        assert get_object_storage().get(thumbnail.object_key).startswith(b"\x89PNG\r\n\x1a\n")
    # Compute is billed through the self-serve preset, not a transform-only quota.
    assert "agent_model" not in tenant.settings_json
