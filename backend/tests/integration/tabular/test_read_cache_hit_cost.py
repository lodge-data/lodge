"""What a stored entity read costs, and that the cheaper path still sees every change.

A hit is served from stored bytes, so what it costs is the statements around them:
authentication, authorization, the compliance gates, and the one fence probe. Each
of those is a round trip to a managed database, so the
number per hit is pinned here. Raising it needs a reason; lowering it needs the
pin moved.

Each request starts from an empty identity map (``_fresh_session``), as a request
in production does with a session of its own; the test session is shared by every
request of a test otherwise.

The second half proves that what the hit path no longer reads twice, or reads in
the probe instead of on its own, still changes the answer: the summary sources,
grants through groups and the tenant, a deactivated user, the FERPA flag.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from backend.api.ontology.entity_cohort_cache import cohort_fence_extensions
from backend.config import settings
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.groups import GroupMember
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.audit.logs import AuditLog
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition,
    EntityTimeSeriesSourceRefCoverage,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.read_cache.fence import read_fence
from backend.modules.ontology.timeseries.observations import insert_entity_timeseries_observation
from backend.modules.permissions import (
    add_group_member,
    add_member,
    create_group,
    grant_group_role,
)
from backend.modules.permissions.tenant_roles import grant_tenant_role, revoke_tenant_role
from backend.tests.conftest import _token_for
from backend.tests.integration.ontology.relationship_traverse_support import build_chain, traverse
from backend.tests.integration.tabular.test_read_cache_cohort import BODY, URL, Harness
from backend.tests.integration.tabular.test_read_cache_page import PARAMS, _seed
from backend.tests.support.read_cache import commit_boundary
from backend.tests.support.statements import Statements

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

#: Statements one stored read costs a project member: the user, the project, the
#: direct grant and its role, the group grants, the tenant grants, and the fence
#: probe (which also reads a cohort's summary sources). On main before this pin a
#: hit cost 15 (page, traversal) and 14 (cohort, 304) in this harness, and the
#: cohort 17 outside it: the harness stubs the three summary-revision statements.
HIT_STATEMENTS = 7

#: A traversal first resolves its start records, because a merged-away one walks
#: from its survivor and the stored response is keyed by what the walk read: the
#: records, the active graph revision, and the two visibility checks.
START_RESOLUTION_STATEMENTS = 4


@pytest.fixture
def member(db_session: Session, project: Project, normal_user: User) -> dict[str, str]:
    """A viewer of the project, as the credential header of a request."""

    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    return {"Authorization": f"Bearer {_token_for(normal_user)}"}


def _fresh_session(db_session: Session) -> None:
    """Forget every loaded row, as a request's own session starts with none."""

    db_session.expunge_all()
    db_session.info.clear()


def _hit_statements(db_session: Session, engine: Engine, send) -> list[str]:
    stored = send()
    assert stored.status_code == 200, stored.text
    assert stored.headers.get("etag"), "the first read must be stored"
    _fresh_session(db_session)
    with Statements(engine) as statements:
        hit = send()
    assert hit.status_code == 200 and hit.content == stored.content
    return statements.seen


def test_a_stored_page_costs_the_pinned_statements(
    client: TestClient,
    db_session: Session,
    engine: Engine,
    project: Project,
    member: dict[str, str],
) -> None:
    _seed(db_session, project)
    params = {"project_id": str(project.id), **PARAMS}

    seen = _hit_statements(
        db_session,
        engine,
        lambda: client.get("/api/ontology/entities/page", params=params, headers=member),
    )

    assert len(seen) == HIT_STATEMENTS, seen


def test_a_stored_cohort_and_its_revalidation_cost_the_pinned_statements(
    client: TestClient,
    db_session: Session,
    engine: Engine,
    project: Project,
    member: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    person = _seed(db_session, project)["Ada"]
    Harness(monkeypatch, person)
    params = {"project_id": str(project.id)}

    seen = _hit_statements(
        db_session,
        engine,
        lambda: client.post(URL, params=params, json=BODY, headers=member),
    )
    assert len(seen) == HIT_STATEMENTS, seen
    # The summary sources are read by the probe, never by statements of their own.
    assert not [s for s in seen if "entity_timeseries_observations" in s and "version" not in s]

    etag = client.post(URL, params=params, json=BODY, headers=member).headers["etag"]
    _fresh_session(db_session)
    with Statements(engine) as statements:
        revalidated = client.post(
            URL, params=params, json=BODY, headers={**member, "If-None-Match": etag}
        )
    assert revalidated.status_code == 304
    assert len(statements.seen) == HIT_STATEMENTS, statements.seen


def test_a_stored_traversal_costs_the_pinned_statements(
    client: TestClient,
    db_session: Session,
    engine: Engine,
    project: Project,
    member: dict[str, str],
) -> None:
    entities, _ = build_chain(db_session, project, ["A", "B", "C"])
    commit_boundary(db_session)
    start = entities[0].id

    seen = _hit_statements(
        db_session,
        engine,
        lambda: traverse(client, project, [start], max_depth=3, headers=member),
    )

    assert len(seen) == HIT_STATEMENTS + START_RESOLUTION_STATEMENTS, seen


# --- the summary sources, read by the probe -------------------------------------------


@pytest.fixture
def published(db_session: Session, project: Project) -> dict[str, Any]:
    """One active time-series mapping with completed coverage, as a publication leaves it."""

    now = datetime(2025, 6, 1, tzinfo=UTC)
    table = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Games",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[],
    )
    db_session.add(table)
    db_session.flush()
    transaction = DataTableTransaction(
        datatable_id=table.id,
        tenant_id=project.tenant_id,
        transaction_type="snapshot",
        parquet_object_key="test/games.parquet",
        committed_at=now,
        idempotency_key=str(uuid.uuid4()),
    )
    db_session.add(transaction)
    db_session.flush()
    table.live_transaction_id = transaction.id
    mapping = TabularOntologyMapping(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        name="Games",
        mapping_config={"identity_columns": ["playerid"], "aggregation": "time_series"},
        schema_fingerprint="schema",
        created_at=now,
        updated_at=now,
    )
    db_session.add(mapping)
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        source_transaction_id=transaction.id,
        schema_fingerprint="schema",
        status="completed",
        completed_at=now,
        created_at=now,
    )
    db_session.add(run)
    db_session.flush()
    db_session.add(
        EntityTimeSeriesPropertyDefinition(
            project_id=project.id,
            tenant_id=project.tenant_id,
            mapping_id=mapping.id,
            definition_fingerprint="fp",
            property_name="points",
            value_column="points",
            timestamp_column="played_at",
            value_type="number",
            shadow="latest",
        )
    )
    coverage = EntityTimeSeriesSourceRefCoverage(
        project_id=project.id,
        tenant_id=project.tenant_id,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        definition_fingerprint="fp",
        source_count=1,
        definition_count=1,
    )
    db_session.add(coverage)
    db_session.commit()
    commit_boundary(db_session)
    return {"table": table, "mapping": mapping, "run": run, "coverage": coverage}


def _summary_fence(db_session: Session, project: Project) -> str | None:
    extensions = cohort_fence_extensions(project.tenant_id)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        fence = read_fence(
            db_session, project_id=project.id, entity_type="player", extensions=extensions
        )
    return fence.extension_fence


def test_a_publication_moves_the_cohort_fence_the_probe_reads(
    db_session: Session, project: Project, published: dict[str, Any]
) -> None:
    fences = [_summary_fence(db_session, project)]
    assert fences[0] is not None

    def changed() -> str | None:
        db_session.commit()
        fence = _summary_fence(db_session, project)
        assert fence not in fences
        fences.append(fence)
        return fence

    # A new committed transaction of the mapped table.
    transaction = DataTableTransaction(
        datatable_id=published["table"].id,
        tenant_id=project.tenant_id,
        transaction_type="append",
        parquet_object_key="test/games-2.parquet",
        committed_at=datetime(2025, 7, 1, tzinfo=UTC),
        idempotency_key=str(uuid.uuid4()),
    )
    db_session.add(transaction)
    db_session.flush()
    published["table"].live_transaction_id = transaction.id
    assert changed() is not None
    # A new coverage run.
    published["coverage"].source_count = 2
    assert changed() is not None
    # A mapping edit.
    published["mapping"].version = (published["mapping"].version or 1) + 1
    assert changed() is not None
    # Coverage that no completed run backs: nothing fences the projection.
    published["coverage"].materialization_run_id = None
    assert changed() is None


def test_a_direct_observation_leaves_nothing_to_fence_a_cohort(
    db_session: Session, project: Project, published: dict[str, Any], admin_user: User
) -> None:
    assert _summary_fence(db_session, project) is not None
    ada = _seed(db_session, project)["Ada"]

    insert_entity_timeseries_observation(
        db_session,
        entity=ada,
        property_name="points",
        observed_at=datetime(2025, 1, 1, tzinfo=UTC),
        value=1,
        value_type="number",
        evidence="direct",
        actor_id=admin_user.id,
    )

    assert _summary_fence(db_session, project) is None


def test_archiving_the_mapped_table_leaves_nothing_to_fence_a_cohort(
    db_session: Session, project: Project, published: dict[str, Any]
) -> None:
    published["table"].archived_at = datetime(2025, 8, 1, tzinfo=UTC)
    db_session.commit()

    assert _summary_fence(db_session, project) is None


# --- authorization and the gates still decide every hit -------------------------------


def _page(client: TestClient, project_id: uuid.UUID, headers: dict[str, str]):
    return client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project_id), **PARAMS},
        headers=headers,
    )


def test_a_grant_through_a_group_admits_and_its_removal_refuses(
    client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    _seed(db_session, project)
    project_id, user_id = project.id, normal_user.id
    headers = {"Authorization": f"Bearer {_token_for(normal_user)}"}
    group = create_group(db_session, name="Scouts", created_by=project.owner_id)
    add_group_member(db_session, group_id=group.id, user_id=user_id)
    grant_group_role(db_session, project_id=project_id, group_id=group.id, role="viewer")
    db_session.commit()
    _fresh_session(db_session)
    assert _page(client, project_id, headers).status_code == 200
    assert _page(client, project_id, headers).status_code == 200

    db_session.execute(text("DELETE FROM group_members WHERE user_id = :user"), {"user": user_id})
    db_session.commit()
    _fresh_session(db_session)

    assert _page(client, project_id, headers).status_code in {403, 404}
    assert not db_session.exec(select(GroupMember).where(GroupMember.user_id == user_id)).all()


def test_a_tenant_wide_grant_admits_and_its_revocation_refuses(
    client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    _seed(db_session, project)
    project_id, tenant_id, user_id = project.id, project.tenant_id, normal_user.id
    normal_user.tenant_id = tenant_id
    db_session.add(normal_user)
    db_session.commit()
    headers = {"Authorization": f"Bearer {_token_for(normal_user)}"}
    viewer = db_session.exec(
        select(RoleDefinition).where(
            RoleDefinition.tenant_id == tenant_id,
            RoleDefinition.key == "viewer",
            RoleDefinition.project_id.is_(None),  # type: ignore[union-attr]
        )
    ).one()
    viewer_id = viewer.id
    grant_tenant_role(
        db_session, tenant_id=tenant_id, role_id=viewer_id, user_id=user_id, principal_kind="user"
    )
    db_session.commit()
    _fresh_session(db_session)
    assert _page(client, project_id, headers).status_code == 200
    assert _page(client, project_id, headers).status_code == 200

    revoke_tenant_role(db_session, tenant_id=tenant_id, role_id=viewer_id, user_id=user_id)
    db_session.commit()
    _fresh_session(db_session)

    assert _page(client, project_id, headers).status_code in {403, 404}


def test_a_deactivated_member_is_refused_a_stored_read(
    client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    member: dict[str, str],
) -> None:
    _seed(db_session, project)
    project_id, user_id = project.id, normal_user.id
    assert _page(client, project_id, member).status_code == 200
    assert _page(client, project_id, member).status_code == 200

    db_session.execute(text("UPDATE users SET is_active = false WHERE id = :id"), {"id": user_id})
    db_session.commit()
    _fresh_session(db_session)

    assert _page(client, project_id, member).status_code == 401


def test_a_ferpa_flag_set_after_the_read_was_stored_records_the_disclosure_on_a_hit(
    client: TestClient,
    db_session: Session,
    project: Project,
    member: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(db_session, project)
    project_id = project.id

    def disclosures() -> int:
        return len(
            db_session.exec(select(AuditLog).where(AuditLog.event_type == "ferpa.disclosure")).all()
        )

    assert _page(client, project_id, member).status_code == 200
    assert disclosures() == 0

    # Another transaction flags the project; this request's session never saw the row.
    db_session.execute(
        text("UPDATE projects SET ferpa_protected = true WHERE id = :id"), {"id": project_id}
    )
    db_session.commit()
    _fresh_session(db_session)
    hit = _page(client, project_id, member)

    assert hit.status_code == 200 and hit.headers["content-encoding"] == "gzip"
    on_hit = disclosures()
    assert on_hit > 0
    # Exactly what a computed read of the same request records.
    monkeypatch.setattr(settings, "read_cache_enabled", False)
    _fresh_session(db_session)
    computed = _page(client, project_id, member)
    assert computed.status_code == 200 and "etag" not in computed.headers
    assert disclosures() - on_hit == on_hit


def test_the_project_row_is_read_once_per_request(
    client: TestClient,
    db_session: Session,
    engine: Engine,
    project: Project,
    member: dict[str, str],
) -> None:
    """Authorization, export controls, IRB, FERPA and the tenant lookup share one load."""

    _seed(db_session, project)
    project_id = project.id
    _page(client, project_id, member)
    _fresh_session(db_session)

    with Statements(engine) as statements:
        _page(client, project_id, member)

    assert len([s for s in statements.seen if s.startswith("SELECT projects.")]) == 1


def test_a_pinned_project_row_is_as_fresh_as_the_identity_map_keeps_it(
    db_session: Session, project: Project
) -> None:
    """A pin keeps an instance loaded; it never serves a value the session did not load."""

    from backend.core.db.session_pins import get_pinned

    pinned = get_pinned(db_session, Project, project.id)
    assert pinned is db_session.get(Project, project.id)
    db_session.commit()
    db_session.execute(
        text("UPDATE projects SET name = 'Renamed elsewhere' WHERE id = :id"), {"id": project.id}
    )
    db_session.commit()

    # A commit expired the pinned instance, so the next access reloads it.
    reloaded = get_pinned(db_session, Project, project.id)
    assert reloaded is not None and reloaded.name == "Renamed elsewhere"
    assert get_pinned(db_session, Project, uuid.uuid4()) is None


def test_fence_extensions_compose_and_any_unfenced_input_disables_caching(
    db_session: Session, project: Project
) -> None:
    """A further input of a read joins the probe as one more ``FenceExtension``."""

    from backend.modules.ontology.read_cache.fence import FenceExtension

    def extension(name: str, value: str | None, **parameters: object) -> FenceExtension:
        return FenceExtension(
            name=name,
            columns=f"CAST(:{name}_value AS text) AS {name}_column",
            parameters={f"{name}_value": value, **parameters},
            fence=lambda row: getattr(row, f"{name}_column"),
        )

    def fence(*extensions: FenceExtension):
        return read_fence(
            db_session, project_id=project.id, entity_type="player", extensions=extensions
        )

    assert fence().extension_fence == ""
    assert fence(extension("a", "x"), extension("b", "y")).extension_fence == "x;y"
    assert fence(extension("a", "x"), extension("b", None)).extension_fence is None
    with pytest.raises(ValueError, match="rebinds"):
        fence(extension("a", "x", shared=1), extension("b", "y", shared=2))
