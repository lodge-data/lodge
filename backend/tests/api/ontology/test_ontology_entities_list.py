"""Entities list endpoint: read-only profile attachment behavior."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy import select as sa_select
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.ontology.registry.core import create_entity
from backend.models.access.users import User
from backend.models.assets.avatars import AssetAvatar
from backend.models.audit.logs import AuditLog
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_profiles.service import ensure_entity_profile
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.permissions import add_member
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.support.acting_person import join_organization
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.integration

_WRITE_PREFIXES = ("INSERT", "UPDATE", "DELETE")


@contextmanager
def _write_capture(engine: Engine) -> Iterator[list[str]]:
    """Capture INSERT/UPDATE/DELETE statements executed on the engine."""

    writes: list[str] = []

    def _capture(conn, cursor, statement, parameters, context, executemany) -> None:
        first_word = statement.lstrip().split(None, 1)[0].upper() if statement.strip() else ""
        if first_word in _WRITE_PREFIXES:
            writes.append(statement)

    event.listen(engine, "before_cursor_execute", _capture)
    try:
        yield writes
    finally:
        event.remove(engine, "before_cursor_execute", _capture)


def _envelope(session: Session, project: Project):
    return start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=project.id,
        source_locator={"row_key": "list-row", "identity": {"id": "list"}},
        trigger_kind="api_test",
        projector_id="api_entity_projector",
        write_scope=f"api:{project.id}",
        stage_statuses={"entity_projection": {"status": "running"}},
    )[1]


def _seed_entity(db_session: Session, project: Project, name: str):
    entity = create_entity(
        db_session,
        project.id,
        "account",
        name,
        {"region": "Midwest"},
        context=f"{name} summary",
        projection_envelope=_envelope(db_session, project),
    )
    db_session.commit()
    return entity


def test_list_entities_serves_existing_profiles_without_writes(
    admin_client: TestClient,
    db_session: Session,
    engine: Engine,
    project: Project,
) -> None:
    profiled = _seed_entity(db_session, project, "Harbor City Bank")
    unprofiled = _seed_entity(db_session, project, "North Harbor Credit Union")
    profile = ensure_entity_profile(db_session, profiled)
    # Make the profile visibly stale AND distinct from the raw entity so the
    # response proves it is served as-is with no rematerialization.
    profile.display_name = "Harbor City Bank (profiled)"
    profile.freshness_status = "stale"
    profile.source_fingerprint = "outdated-fingerprint"
    db_session.add(profile)
    db_session.add(
        AssetAvatar(
            tenant_id=project.tenant_id,
            project_id=project.id,
            asset_kind="entity",
            asset_id=profiled.id,
            object_key=f"test/entity/{profiled.id}",
            content_type="image/png",
            size_bytes=4,
        )
    )
    db_session.commit()

    with _write_capture(engine) as writes:
        response = admin_client.get(
            "/api/ontology/entities", params={"project_id": str(project.id)}
        )

    assert response.status_code == 200, response.text
    assert writes == [], "GET /api/ontology/entities must not write"
    rows = {row["id"]: row for row in response.json()}
    assert set(rows) == {str(profiled.id), str(unprofiled.id)}

    profiled_row = rows[str(profiled.id)]
    assert profiled_row["canonical_name"] == "Harbor City Bank (profiled)"
    assert profiled_row["profile"]["display_name"] == "Harbor City Bank (profiled)"
    assert profiled_row["profile"]["properties"]["region"] == "Midwest"
    assert profiled_row["avatar_url"] == f"/api/assets/entity/{profiled.id}/avatar"

    unprofiled_row = rows[str(unprofiled.id)]
    assert unprofiled_row["profile"] is None
    assert unprofiled_row["canonical_name"] == "North Harbor Credit Union"
    assert unprofiled_row["avatar_url"] is None

    # The stale profile row must survive untouched (no rematerialization).
    db_session.expire_all()
    persisted = db_session.scalars(
        select(EntityProfile).where(col(EntityProfile.entity_id) == profiled.id)
    ).one()
    assert persisted.freshness_status == "stale"
    assert persisted.source_fingerprint == "outdated-fingerprint"
    # And the unprofiled entity must not have gained a profile row.
    assert (
        db_session.scalars(
            select(EntityProfile).where(col(EntityProfile.entity_id) == unprofiled.id)
        ).one_or_none()
        is None
    )


def test_list_entities_serves_live_values_when_the_entity_outran_its_profile(
    admin_client: TestClient,
    db_session: Session,
    engine: Engine,
    project: Project,
) -> None:
    """A materialization that rewrote the entity after its profile snapshot
    (hourly readings, daily bars) must show on the list without a write."""
    entity = _seed_entity(db_session, project, "Weather at Suez Canal")
    profile = ensure_entity_profile(db_session, entity)
    profile.display_name = "Weather at Suez Canal"
    db_session.add(profile)
    db_session.commit()
    assert profile.profile_properties["region"] == "Midwest"

    # The next materialization writes the row after the snapshot was taken.
    db_session.refresh(entity)
    entity.properties = {**entity.properties, "region": "Red Sea", "wind_speed": 17.4}
    entity.updated_at = profile.materialized_at + timedelta(minutes=5)
    db_session.add(entity)
    db_session.commit()

    with _write_capture(engine) as writes:
        response = admin_client.get(
            "/api/ontology/entities", params={"project_id": str(project.id)}
        )

    assert response.status_code == 200, response.text
    assert writes == [], "GET /api/ontology/entities must not write"
    row = {item["id"]: item for item in response.json()}[str(entity.id)]
    assert row["canonical_name"] == "Weather at Suez Canal"
    assert row["properties"]["region"] == "Red Sea"
    assert row["properties"]["wind_speed"] == 17.4
    assert row["profile"]["properties"]["wind_speed"] == 17.4
    assert row["profile"]["freshness"]["status"] == "stale"

    db_session.expire_all()
    persisted = db_session.scalars(
        select(EntityProfile).where(col(EntityProfile.entity_id) == entity.id)
    ).one()
    assert persisted.profile_properties["region"] == "Midwest", (
        "no rematerialization on a list read"
    )


def test_list_entities_offset_pages_use_stable_order_without_overlap(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    seeded = {_seed_entity(db_session, project, f"Paged Bank {index}").id for index in range(5)}

    first = admin_client.get(
        "/api/ontology/entities",
        params={"project_id": str(project.id), "limit": 3, "offset": 0},
    )
    second = admin_client.get(
        "/api/ontology/entities",
        params={"project_id": str(project.id), "limit": 3, "offset": 3},
    )
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    first_ids = [uuid.UUID(row["id"]) for row in first.json()]
    second_ids = [uuid.UUID(row["id"]) for row in second.json()]
    assert len(first_ids) == 3
    assert len(second_ids) == 2
    assert set(first_ids).isdisjoint(second_ids)
    assert set(first_ids + second_ids) == seeded


def test_list_entities_summary_omits_heavy_detail(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = _seed_entity(db_session, project, "Compact Bank")
    ensure_entity_profile(db_session, entity)
    db_session.commit()

    response = admin_client.get(
        "/api/ontology/entities",
        params={"project_id": str(project.id), "view": "summary"},
    )

    assert response.status_code == 200, response.text
    rows = response.json()
    for row in rows:
        assert row.pop("created_at") and row.pop("updated_at")
    assert rows == [
        {
            "id": str(entity.id),
            "entity_type": "account",
            "canonical_name": "Compact Bank",
            "mention_count": 1,
            "avatar_url": None,
        }
    ]


def test_list_entities_summary_and_projection_show_the_name_a_person_set(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """The lighter views skip profiles, but a display name someone set must
    still win over the column a materialization rewrites."""
    from backend.modules.ontology.entity_profiles.service import update_entity_profile_overrides

    entity = _seed_entity(db_session, project, "^VIX")
    update_entity_profile_overrides(
        db_session,
        entity,
        actor_id=None,
        authority="system",
        display_name="VIX volatility index",
    )
    db_session.commit()
    # The next materialization writes the source column back.
    db_session.refresh(entity)
    entity.canonical_name = "^VIX"
    db_session.add(entity)
    db_session.commit()

    summary = admin_client.get(
        "/api/ontology/entities",
        params={"project_id": str(project.id), "view": "summary"},
    )
    assert summary.status_code == 200, summary.text
    assert summary.json()[0]["canonical_name"] == "VIX volatility index"

    projected = admin_client.get(
        "/api/ontology/entities",
        params={"project_id": str(project.id), "fields": "region"},
    )
    assert projected.status_code == 200, projected.text
    row = projected.json()[0]
    assert row["canonical_name"] == "VIX volatility index"
    assert row["properties"] == {"region": "Midwest"}


def test_list_entities_omits_a_record_the_caller_cannot_read_until_cleared(
    user_client: TestClient,
    db_session: Session,
    normal_user: User,
    project: Project,
) -> None:
    restricted = _seed_entity(db_session, project, "Restricted Bank")
    open_entity = _seed_entity(db_session, project, "Open Bank")
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    defined = define_dimension(db_session, project, "bank_access", ["staff"])
    restrict_entity(db_session, defined, restricted.id, "staff")
    db_session.commit()

    for view in ("summary", "full"):
        response = user_client.get(
            "/api/ontology/entities",
            params={"project_id": str(project.id), "view": view},
        )
        assert response.status_code == 200, response.text
        assert [row["id"] for row in response.json()] == [str(open_entity.id)]
        assert "Restricted Bank" not in response.text
        assert "policy" not in response.json()[0]

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()
    cleared = user_client.get(
        "/api/ontology/entities",
        params={"project_id": str(project.id), "view": "summary"},
    )
    assert cleared.status_code == 200, cleared.text
    assert {row["canonical_name"] for row in cleared.json()} == {"Restricted Bank", "Open Bank"}


def test_entity_detail_still_materializes_profiles(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """The detail endpoint keeps ensure_entity_profile (list is the exception)."""

    entity = _seed_entity(db_session, project, "Detail Bank")

    response = admin_client.get(f"/api/ontology/entities/{entity.id}")

    assert response.status_code == 200, response.text
    assert response.json()["profile"]["display_name"] == "Detail Bank"
    db_session.expire_all()
    assert (
        db_session.scalars(
            select(EntityProfile).where(col(EntityProfile.entity_id) == entity.id)
        ).one_or_none()
        is not None
    )


def test_entity_detail_rejects_mismatched_project_context(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = _seed_entity(db_session, project, "Project Bound Bank")

    response = admin_client.get(
        f"/api/ontology/entities/{entity.id}",
        params={"project_id": str(uuid.uuid4())},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Entity not found"


def test_entity_detail_withholds_a_restricted_record_until_clearance(
    user_client: TestClient,
    db_session: Session,
    normal_user: User,
    project: Project,
) -> None:
    join_organization(db_session, normal_user, project.tenant_id)
    entity = _seed_entity(db_session, project, "Marked Detail Bank")
    entity_id = entity.id
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    defined = define_dimension(db_session, project, "detail_access", ["staff"])
    restrict_entity(db_session, defined, entity_id, "staff")
    db_session.commit()

    denied = user_client.get(f"/api/ontology/entities/{entity_id}")

    assert denied.status_code == 404
    assert denied.json() == {"detail": "Entity not found"}

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()

    allowed = user_client.get(f"/api/ontology/entities/{entity_id}")

    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["canonical_name"] == "Marked Detail Bank"


def test_entity_detail_withholds_an_embed_restricted_record_from_a_public_read(
    user_client: TestClient,
    db_session: Session,
    normal_user: User,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A signed-in read admits the record; the same read served publicly needs ``embed``."""

    from backend.api.ontology import entities as entities_route

    entity = _seed_entity(db_session, project, "Internal Bank")
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(db_session, defined, "entity", entity.id, "embed", "public")
    db_session.commit()

    signed_in = user_client.get(f"/api/ontology/entities/{entity.id}")
    assert signed_in.status_code == 200, signed_in.text

    real_get_session = entities_route.get_session

    @contextmanager
    def public_session():
        with public_disclosure(), real_get_session() as session:
            yield session

    monkeypatch.setattr(entities_route, "get_session", public_session)
    public = user_client.get(f"/api/ontology/entities/{entity.id}")
    assert public.status_code == 404
    assert public.json() == {"detail": "Entity not found"}


def test_app_bridge_entity_reads_enforce_export_controls(
    user_client: TestClient,
    db_session: Session,
    normal_user: User,
    project: Project,
) -> None:
    entity = _seed_entity(db_session, project, "Classified Bank")
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    project.export_controls = {"classification": "ITAR"}
    project.ferpa_protected = True
    db_session.add(project)
    db_session.commit()

    responses = (
        user_client.get("/api/ontology/entities", params={"project_id": str(project.id)}),
        user_client.get("/api/ontology/entities/facets", params={"project_id": str(project.id)}),
        user_client.get(
            f"/api/ontology/entities/{entity.id}", params={"project_id": str(project.id)}
        ),
    )
    assert [response.status_code for response in responses] == [403, 403, 403]
    denied_disclosures = (
        db_session.execute(
            sa_select(AuditLog)
            .where(AuditLog.event_type == "ferpa.disclosure")
            .where(
                AuditLog.target_type.in_(
                    ("ontology_entities", "ontology_entity_facets", "ontology_entity")
                )
            )
        )
        .scalars()
        .all()
    )
    assert denied_disclosures == []


def test_app_bridge_entity_reads_emit_durable_ferpa_disclosures(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = _seed_entity(db_session, project, "Student Bank")
    project.ferpa_protected = True
    db_session.add(project)
    db_session.commit()

    responses = (
        admin_client.get("/api/ontology/entities", params={"project_id": str(project.id)}),
        admin_client.get("/api/ontology/entities/facets", params={"project_id": str(project.id)}),
        admin_client.get(
            f"/api/ontology/entities/{entity.id}", params={"project_id": str(project.id)}
        ),
    )
    assert [response.status_code for response in responses] == [200, 200, 200]

    db_session.expire_all()
    disclosures = (
        db_session.execute(
            sa_select(AuditLog)
            .where(AuditLog.event_type == "ferpa.disclosure")
            .where(
                AuditLog.target_type.in_(
                    ("ontology_entities", "ontology_entity_facets", "ontology_entity")
                )
            )
        )
        .scalars()
        .all()
    )
    assert {row.target_type for row in disclosures} == {
        "ontology_entities",
        "ontology_entity_facets",
        "ontology_entity",
    }
    by_type = {row.target_type: row for row in disclosures}
    assert by_type["ontology_entities"].target_id == str(project.id)
    assert by_type["ontology_entity_facets"].target_id == str(project.id)
    assert by_type["ontology_entity"].target_id == str(entity.id)
    assert all(row.user_agent == "testclient" for row in disclosures)


def test_property_values_lists_complete_vocabulary_paged(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """The values endpoint serves the WHOLE vocabulary, searchable and
    paged — facets deliberately truncate to a sample; this must not."""

    from backend.models.knowledge.ontology_property_values import (
        OntologyPropertyValue,
    )

    for index in range(12):
        entity = create_entity(
            db_session,
            project.id,
            "account",
            f"Vocab Entity {index}",
            {"region": f"Region {index:02d}"},
            context="vocab",
            projection_envelope=_envelope(db_session, project),
        )
        db_session.add(
            OntologyPropertyValue(
                tenant_id=project.tenant_id,
                project_id=project.id,
                target_kind="entity",
                entity_id=entity.id,
                property_name="region",
                value_type="string",
                raw_text=f"Region {index:02d}",
                value_text=f"Region {index:02d}",
            )
        )
    db_session.commit()

    first = admin_client.get(
        "/api/ontology/entities/property-values",
        params={"project_id": str(project.id), "key": "region", "limit": 5},
    )
    assert first.status_code == 200
    page = first.json()
    assert len(page["values"]) == 5
    assert page["total_values"] >= 12
    assert page["has_more"] is True

    rest = admin_client.get(
        "/api/ontology/entities/property-values",
        params={
            "project_id": str(project.id),
            "key": "region",
            "limit": 200,
            "offset": 5,
        },
    )
    assert rest.status_code == 200
    values = {row["value"] for row in page["values"]} | {
        row["value"] for row in rest.json()["values"]
    }
    assert {f"Region {i:02d}" for i in range(12)} <= values

    searched = admin_client.get(
        "/api/ontology/entities/property-values",
        params={"project_id": str(project.id), "key": "region", "q": "region 07"},
    )
    assert searched.status_code == 200
    hits = searched.json()["values"]
    assert [row["value"] for row in hits] == ["Region 07"]
    assert searched.json()["has_more"] is False
