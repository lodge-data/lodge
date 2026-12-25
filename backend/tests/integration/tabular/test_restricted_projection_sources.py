"""Restricted sources cannot contribute to a readable merged-owner projection."""

import uuid
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.identity_resolution_constants import GRAPH_REVISION_ACTIVE
from backend.models.knowledge.identity_resolution_graph import EntityGraphRevision
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.tests.conftest import _token_for
from backend.tests.integration.misc import transitions_support as support
from backend.tests.integration.misc.transitions_fixtures import (  # noqa: F401
    SummaryWorker,
    roster_fixture,
    summary_builds_fixture,
)
from backend.tests.support.database_roles import owner_role
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)
from backend.tests.support.protected_values import protect_property
from backend.tests.support.read_cache import commit_boundary
from backend.tests.support.worker_job_helpers import client as redis_client_fixture

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]
GENDER = "MALE"


@pytest.fixture
def redis_backend():
    yield from redis_client_fixture.__wrapped__()


@pytest.mark.parametrize(
    "source_restriction", ["record", "aggregate", "property", "aggregate_property"]
)
def test_a_hidden_source_does_not_contribute_to_a_visible_merged_owner(
    client: TestClient,
    db_session: Session,
    project: Project,
    roster: support.Dataset,
    normal_user: User,
    summary_builds: SummaryWorker,
    source_restriction: str,
    monkeypatch: pytest.MonkeyPatch,
    redis_backend,
) -> None:
    """A merged source denied to this operation cannot contribute its history."""
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    headers = {"Authorization": f"Bearer {_token_for(normal_user)}"}
    body = support.transitions_body(GENDER, support.SEASONS[1:], rows="all", count_by=[])
    before = support.read_transitions(client, project, body, headers)
    players = {str(entity): player for player, entity in roster.entity_by_player.items()}
    paired = sorted(
        {row[0] for row in before["rows"] if row[2] != row[3]}, key=lambda entity: players[entity]
    )
    seasons = set(support.SEASONS[1:])
    stints = {
        entity: [
            stint
            for stint in roster.stints
            if stint.player == players[entity] and stint.season in seasons
        ]
        for entity in paired
    }
    owner_id, source_id = next(
        (a, b)
        for a in paired
        for b in paired
        if a != b
        and {stint.team for stint in stints[b]} - {stint.team for stint in stints[a]}
        and {stint.first_game for stint in stints[b]} - {stint.first_game for stint in stints[a]}
        and any(
            (candidate.last_game or "")
            > max(
                (
                    existing.last_game or ""
                    for existing in stints[a]
                    if existing.season == candidate.season
                ),
                default="",
            )
            and candidate.team
            not in {existing.team for existing in stints[a] if existing.season == candidate.season}
            for candidate in stints[b]
        )
    )
    owner, source = uuid.UUID(owner_id), uuid.UUID(source_id)
    expected = [row for row in before["rows"] if row[0] == owner_id]
    assert expected and source != owner
    revision = EntityGraphRevision(
        project_id=project.id,
        tenant_id=project.tenant_id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
    )
    db_session.add(revision)
    db_session.flush()
    with owner_role(db_session):
        db_session.execute(
            text("""INSERT INTO entity_graph_effective_memberships
                (id, tenant_id, revision_id, canonical_entity_id, member_entity_id,
                 created_at, updated_at, membership_status)
                VALUES (gen_random_uuid(), :tenant, :revision, :owner, :source,
                        now(), now(), 'merged')"""),
            {
                "tenant": project.tenant_id,
                "revision": revision.id,
                "owner": owner,
                "source": source,
            },
        )
        db_session.execute(
            text("UPDATE projects SET active_entity_graph_revision_id=:revision WHERE id=:project"),
            {"revision": revision.id, "project": project.id},
        )
    defined = define_dimension(db_session, project, "scouting", ["staff"])
    if source_restriction == "record":
        restrict_entity(db_session, defined, source, "staff")
    elif source_restriction == "aggregate":
        restrict_operation(db_session, defined, "entity", source, "aggregate", "staff")
    elif source_restriction == "aggregate_property":
        restrict_operation(
            db_session,
            defined,
            "entity",
            source,
            "aggregate",
            "staff",
            property_name="sp_minutes_share",
        )
    else:
        protect_property(db_session, defined, source, "sp_minutes_share", "staff")
    db_session.commit()
    commit_boundary(db_session)

    from backend.api.ontology import entity_cohort_restricted, restricted_projection_cache
    from backend.modules.ontology.timeseries import summary_integrity
    from backend.workers import summary_integrity as integrity_worker

    client_cache = redis_backend

    @contextmanager
    def system_session():
        with owner_role(db_session):
            yield db_session

    monkeypatch.setattr(summary_integrity, "cache_client", lambda: client_cache)
    monkeypatch.setattr(integrity_worker, "cache_client", lambda: client_cache)
    monkeypatch.setattr(restricted_projection_cache, "cache_client", lambda: client_cache)
    monkeypatch.setattr(
        restricted_projection_cache.summary_redis_budget,
        "write",
        lambda client, entries, *, ttl: all(client.set(k, v, ex=ttl) for k, v in entries.items()),
    )
    computations = []
    original_summarize = entity_cohort_restricted.summarize_cached_cohort
    original_admission = entity_cohort_restricted.restricted_cohort_sources
    admissions = []

    def record_admission(*args, **kwargs):
        result = original_admission(*args, **kwargs)
        admissions.append({item.source_entity_id for item in result.sources})
        return result

    monkeypatch.setattr(entity_cohort_restricted, "restricted_cohort_sources", record_admission)

    def counted_summarize(*args, **kwargs):
        computations.append(1)
        return original_summarize(*args, **kwargs)

    monkeypatch.setattr(entity_cohort_restricted, "summarize_cached_cohort", counted_summarize)
    monkeypatch.setattr(integrity_worker.runtime, "get_session", system_session)
    monkeypatch.setattr(
        integrity_worker.verify_summary_integrity,
        "send",
        integrity_worker.verify_summary_integrity.fn,
    )

    visible_owner = client.get(f"/api/ontology/entities/{owner}", headers=headers)
    assert visible_owner.status_code == 200, visible_owner.text
    commit_boundary(db_session)
    warming = support.post(client, project, body, headers)
    assert warming.status_code == 503
    assert warming.json()["detail"]["code"] == "summary_projection_warming"
    after = support.read_transitions(client, project, body, headers)
    assert computations == [1]
    assert support.read_transitions(client, project, body, headers) == after
    assert computations == [1]
    owner_rows = [row for row in after["rows"] if row[0] == str(owner)]
    assert (source in admissions[-1]) == (source_restriction == "aggregate_property")
    if source_restriction == "aggregate_property":
        # Hiding one property must not hide the source's unrelated, readable values.
        source_only_teams = {s.team for s in stints[source_id]} - {s.team for s in stints[owner_id]}
        events = [dict(zip(after["row_columns"], row, strict=True)) for row in owner_rows]
        source_sides = [
            event[f"{side}_values"]
            for event in events
            for side in ("from", "to")
            if event[f"{side}_group"] in source_only_teams
        ]
        assert source_sides
        assert all(values[2] is None for values in source_sides)
    else:
        assert owner_rows == expected
    assert str(source) not in {row[0] for row in after["rows"]}

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()
    commit_boundary(db_session)
    first_granted = support.post(client, project, body, headers)
    assert first_granted.status_code == 200, first_granted.text
    if first_granted.json()["summary_projection"]["status"] == "stale":
        with (
            tenant_scope(project.tenant_id),
            principal_scope(AccessPrincipal("user", str(normal_user.id))),
        ):
            assert summary_builds.build()
    granted = support.post(client, project, body, headers)
    assert granted.status_code == 200, granted.text
    assert granted.json()["summary_projection"]["status"] == "current"
    assert source in admissions[-1]
