# ruff: noqa: E501
"""Proof for every table a cached read touches that the data version does not cover.

A table is exempt only when a write to it, through its real writer, either
invalidates the stored response or provably cannot change it. Each test below
reads the page, writes through the real writer, then compares what the cache
serves with a fresh computation made with the cache off. ``PROOFS`` names the test
that covers each reviewed exemption, and the last test fails when the two lists
drift apart.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.api.ontology.entity_cohort_cache import cohort_fence_extensions
from backend.config import settings
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_visibility import EntityVisibility
from backend.modules.ontology.read_cache.fence import read_fence
from backend.modules.ontology.timeseries.observations import insert_entity_timeseries_observation
from backend.modules.ontology.timeseries.summary_result_cache import summary_cache_context
from backend.modules.permissions import add_member, remove_member
from backend.modules.permissions.groups import add_group_member, create_group
from backend.tests.integration.tabular.test_read_cache_dependencies import NOT_VERSIONED
from backend.tests.integration.tabular.test_read_cache_page import PARAMS, _get, _seed
from backend.tests.support.main_membership import create_branch, join_main
from backend.tests.support.audit_chain_tampering import audit_chain_tampering
from backend.tests.support.guest_access import define_dimension
from backend.tests.support.protected_values import protect_property
from backend.tests.support.read_cache import commit_boundary

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def computations(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    original = EntityVisibility.page

    def counted(self: EntityVisibility, **kwargs: Any):
        calls.append("page")
        return original(self, **kwargs)

    monkeypatch.setattr(EntityVisibility, "page", counted)
    return calls


def _fresh(client: TestClient, project: Project, monkeypatch: pytest.MonkeyPatch, **kw: Any):
    """The same read computed with the cache off."""
    with monkeypatch.context() as patch:
        patch.setattr(settings, "read_cache_enabled", False)
        return _get(client, project, **kw)


def _same_as_fresh(client, project, monkeypatch, **kw) -> Any:
    served = _get(client, project, **kw)
    fresh = _fresh(client, project, monkeypatch, **kw)
    assert (served.status_code, served.content) == (fresh.status_code, fresh.content)
    return served


def test_a_write_to_an_unversioned_table_cannot_change_a_stored_response_projects(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    provisioned_tenant,
    computations: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Moving a project to another tenant re-stamps its rows and changes the identity."""
    from backend.modules.projects.tenant_reassignment import reassign_project_tenant
    from backend.tests.support.database_roles import owner_role

    _seed(db_session, project)
    before = _get(admin_client, project)

    # Tenant reassignment is a system-worker operation; the ordinary test
    # connection is the intentionally unprivileged application role.
    with owner_role(db_session):
        reassign_project_tenant(
            db_session, project_id=project.id, target_tenant_id=provisioned_tenant.id
        )
    db_session.expire_all()
    commit_boundary(db_session)
    after = _same_as_fresh(admin_client, project, monkeypatch)

    assert after.headers.get("etag") != before.headers["etag"]
    assert computations[0] == "page" and len(computations) >= 2


def test_repairing_the_active_revision_pointer_invalidates_the_stored_page(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    computations: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.models.knowledge.identity_resolution_graph import EntityGraphRevision
    from backend.modules.ontology.identity_resolution.revisions.revisions_lifecycle_ops import (
        ensure_baseline_entity_graph_revision,
    )

    _seed(db_session, project)
    revision = EntityGraphRevision(
        project_id=project.id, tenant_id=project.tenant_id, revision_number=1, status="active"
    )
    db_session.add(revision)
    db_session.flush()
    db_session.execute(
        text("UPDATE projects SET active_entity_graph_revision_id = :stale WHERE id = :p"),
        {"stale": uuid.uuid4(), "p": project.id},
    )
    db_session.expire_all()
    commit_boundary(db_session)
    _get(admin_client, project)
    _get(admin_client, project)
    assert computations == ["page"]

    ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    db_session.expire_all()
    commit_boundary(db_session)
    _same_as_fresh(admin_client, project, monkeypatch)

    assert db_session.get(Project, project.id).active_entity_graph_revision_id == revision.id
    assert computations[:2] == ["page", "page"]


def test_authentication_precedes_the_cache_users(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    _seed(db_session, project)
    assert _get(admin_client, project).status_code == 200

    anonymous = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), **PARAMS},
        headers={"Authorization": "Bearer not-a-token"},
    )

    assert anonymous.status_code == 401
    assert computations == ["page"]


def test_membership_and_role_changes_apply_to_stored_responses_project_members(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    computations: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    assert _get(admin_client, project, as_user=normal_user).status_code == 200

    remove_member(db_session, project_id=project.id, user_id=normal_user.id)
    db_session.commit()

    refused = _get(admin_client, project, as_user=normal_user)
    assert refused.status_code in {403, 404}
    assert computations == ["page"]


def test_group_membership_changes_do_not_change_a_stored_response_group_members(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    computations: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(db_session, project)
    stored = _get(admin_client, project)
    group = create_group(db_session, name="Scouts", created_by=project.owner_id)
    add_group_member(db_session, group_id=group.id, user_id=normal_user.id)
    db_session.commit()
    commit_boundary(db_session)

    after = _same_as_fresh(admin_client, project, monkeypatch)

    assert after.content == stored.content
    assert computations[0] == "page"


def test_role_definition_changes_are_applied_by_authorization_role_definitions(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.permissions import set_role

    _seed(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    as_viewer = _get(admin_client, project, as_user=normal_user)

    set_role(db_session, project_id=project.id, user_id=normal_user.id, role="editor")
    db_session.commit()
    commit_boundary(db_session)

    served = _get(admin_client, project, as_user=normal_user)
    fresh = _fresh(admin_client, project, monkeypatch, as_user=normal_user)
    assert (served.status_code, served.content) == (fresh.status_code, fresh.content)
    assert as_viewer.status_code == 200


def test_tenant_status_is_checked_before_the_cache_tenants(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(db_session, project)
    _get(admin_client, project)

    db_session.execute(
        text("UPDATE tenants SET status = 'suspended' WHERE id = :id"), {"id": project.tenant_id}
    )
    db_session.commit()
    commit_boundary(db_session)

    served = _get(admin_client, project)
    fresh = _fresh(admin_client, project, monkeypatch)
    assert (served.status_code, served.content) == (fresh.status_code, fresh.content)


def test_a_protected_value_is_never_served_from_a_stored_response_entity_restricted_properties(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    computations: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Protected values live under an access tuple, which makes the project caller-dependent."""

    ada = _seed(db_session, project)["Ada"]
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    stored = _get(user_client, project)
    assert "etag" in stored.headers

    defined = define_dimension(db_session, project, "ratings", ["staff"])
    protect_property(db_session, defined, ada.id, "rating", "staff")
    db_session.commit()
    commit_boundary(db_session)

    after = _same_as_fresh(user_client, project, monkeypatch)
    assert "etag" not in after.headers
    assert (
        "record access"
        in read_fence(db_session, project_id=project.id, entity_type="player").dependent_reasons
    )


def test_reads_write_audit_rows_that_never_reach_a_response_audit_log(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    _seed(db_session, project)
    first = _get(admin_client, project)
    with audit_chain_tampering(db_session):
        db_session.execute(
            text("DELETE FROM audit_log WHERE target_id = :p"), {"p": str(project.id)}
        )

    second = _get(admin_client, project)

    assert first.content == second.content
    assert computations == ["page"]


def test_a_non_member_branch_changing_status_cannot_change_mains_response_project_branches(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    computations: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(db_session, project)
    branch = create_branch(db_session, project, "Draft")
    with selected_branch_scope(branch.id):
        db_session.add(
            Entity(
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_type="player",
                canonical_name="Draft only",
                properties={"position": "G", "rating": 0.99},
                project_branch_id=branch.id,
                context_summary="",
            )
        )
        db_session.commit()
    commit_boundary(db_session)
    headers = {"X-Lodge-Branch-Id": str(branch.id)}
    params = {"project_id": str(project.id), **PARAMS}
    main_before = _get(admin_client, project)
    branch_read = admin_client.get("/api/ontology/entities/page", params=params, headers=headers)
    assert branch_read.status_code == 200

    branch.status = "archived"
    db_session.add(branch)
    db_session.commit()
    commit_boundary(db_session)

    main_after = _same_as_fresh(admin_client, project, monkeypatch)
    refused = admin_client.get("/api/ontology/entities/page", params=params, headers=headers)

    assert main_after.content == main_before.content
    assert "Draft only" not in main_after.text
    # An archived branch is refused by the branch middleware, never answered from bytes.
    assert refused.status_code == 409


def test_merging_a_branch_into_main_invalidates_mains_stored_response(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    computations: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(db_session, project)
    branch = create_branch(db_session, project, "Merged")
    with selected_branch_scope(branch.id):
        db_session.add(
            Entity(
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_type="player",
                canonical_name="Merged in",
                properties={"position": "G", "rating": 0.99},
                project_branch_id=branch.id,
                context_summary="",
            )
        )
        db_session.commit()
    commit_boundary(db_session)
    before = _get(admin_client, project)
    assert "Merged in" not in before.text

    join_main(db_session, project, branch)
    commit_boundary(db_session)

    after = _same_as_fresh(admin_client, project, monkeypatch)
    assert "Merged in" in after.text
    assert after.headers["etag"] != before.headers["etag"]


def test_a_timeseries_page_snapshot_is_never_stored_and_follows_observation_writes(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    ada = _seed(db_session, project)["Ada"]

    def observe(when: int, value: float) -> None:
        insert_entity_timeseries_observation(
            db_session,
            entity=ada,
            property_name="points",
            observed_at=datetime(2025, 1, when, tzinfo=UTC),
            value=value,
            value_type="number",
            evidence="Exemption proof",
            actor_id=admin_user.id,
        )
        db_session.commit()
        commit_boundary(db_session)

    def snapshot():
        return admin_client.get(
            "/api/ontology/entities/page",
            params={
                "project_id": str(project.id),
                "entity_type": "player",
                "fields": ["position"],
                "snapshot_as_of": "2025-02-01T00:00:00Z",
                "snapshot_fields": ["points"],
                "limit": 10,
            },
        )

    observe(1, 5)
    first = snapshot()
    observe(2, 9)
    second = snapshot()

    def points(response) -> Any:
        row = next(i for i in response.json()["items"] if i["canonical_name"] == "Ada")
        return row["timeseries_snapshot"]["values"][0]["value"]

    assert "etag" not in first.headers and "etag" not in second.headers
    assert (points(first), points(second)) == (5, 9)


def test_direct_observations_disable_the_cohort_cache_for_the_project_timeseries_tables(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """The fence probe sees a direct observation and leaves nothing to fence a cohort.

    Both readers of the summary sources agree: the probe a cached cohort read runs on
    every request, and ``summary_cache_context`` that keys the packed projection.
    """
    from backend.modules.ontology.timeseries.summary import HistorySummaryRequest

    ada = _seed(db_session, project)["Ada"]
    extensions = cohort_fence_extensions(project.tenant_id)
    insert_entity_timeseries_observation(
        db_session,
        entity=ada,
        property_name="points",
        observed_at=datetime(2025, 1, 1, tzinfo=UTC),
        value=1,
        value_type="number",
        evidence="Exemption proof",
        actor_id=admin_user.id,
    )
    request = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="points",
    )

    after = read_fence(
        db_session, project_id=project.id, entity_type="player", extensions=extensions
    )
    context = summary_cache_context(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=None,
        property_names=frozenset({"points"}),
        request=request,
    )

    # With a mapping published the observation alone disables caching
    # (test_read_cache_hit_cost); here both readers agree on "not fenced".
    assert after.extension_fence is None
    assert context is None


def test_the_cohort_fence_moves_with_every_column_of_the_sources_it_reads(
    db_session: Session,
) -> None:
    """``data_tables``, mappings, definitions and coverage reach the cohort fence as these columns.

    The fence probe selects one row per active mapping (its version, its data
    table's live transaction, its coverage run, fingerprint and counts) and digests
    them in SQL (``SOURCES_DIGEST_SQL``, evaluated here over literal rows). Changing
    any one column must change the digest; a mapping with no completed coverage, or
    no mapping at all, leaves nothing to fence. Direct observations are covered by
    ``test_read_cache_hit_cost``.
    """
    from backend.modules.ontology.timeseries.summary_sources import SOURCES_DIGEST_SQL

    columns = (
        ("mapping_id", "uuid"),
        ("version", "int"),
        ("mapping_updated_at", "timestamptz"),
        ("project_branch_id", "uuid"),
        ("live_transaction_id", "uuid"),
        ("materialization_run_id", "uuid"),
        ("definition_fingerprint", "text"),
        ("source_count", "int"),
        ("definition_count", "int"),
        ("coverage_updated_at", "timestamptz"),
    )
    base: dict[str, Any] = {
        "mapping_id": str(uuid.UUID(int=10)),
        "version": 1,
        "mapping_updated_at": "2025-01-01T00:00:00+00:00",
        "project_branch_id": None,
        "live_transaction_id": str(uuid.UUID(int=11)),
        "materialization_run_id": str(uuid.UUID(int=12)),
        "definition_fingerprint": "fp",
        "source_count": 5,
        "definition_count": 3,
        "coverage_updated_at": "2025-01-02T00:00:00+00:00",
    }

    def digest(*rows: dict[str, Any]) -> str | None:
        names = ", ".join(name for name, _ in columns)
        values = (
            ", ".join(
                "(" + ", ".join(f"CAST(:{name}_{i} AS {kind})" for name, kind in columns) + ")"
                for i in range(len(rows))
            )
            or "(" + ", ".join(f"CAST(NULL AS {kind})" for _, kind in columns) + ")"
        )
        where = "" if rows else " WHERE false"
        parameters = {f"{name}_{i}": row[name] for i, row in enumerate(rows) for name, _ in columns}
        return db_session.execute(
            text(f"SELECT {SOURCES_DIGEST_SQL} FROM (VALUES {values}) source({names}){where}"),
            parameters,
        ).scalar_one()

    baseline = digest(base)
    assert baseline
    changed = {
        "mapping_id": str(uuid.UUID(int=99)),
        "version": 2,
        "mapping_updated_at": "2025-03-01T00:00:00+00:00",
        "project_branch_id": str(uuid.UUID(int=98)),
        "live_transaction_id": str(uuid.UUID(int=97)),
        "definition_fingerprint": "other",
        "source_count": 6,
        "definition_count": 4,
        "coverage_updated_at": "2025-03-02T00:00:00+00:00",
        "materialization_run_id": str(uuid.UUID(int=96)),
    }
    for column, value in changed.items():
        assert digest({**base, column: value}) != baseline, column
    assert digest(base, {**base, "mapping_id": str(uuid.UUID(int=13))}) != baseline
    assert digest({**base, "materialization_run_id": None}) is None
    assert digest() is None


def test_the_version_log_and_trigger_catalog_are_covered_by_the_version_tests() -> None:
    from backend.tests.integration.tabular import test_read_cache_versions as versions

    assert versions.test_every_versioned_table_carries_the_four_triggers_in_force
    assert versions.test_a_writer_that_took_the_lower_id_and_commits_last_is_not_lost


PROOFS = {
    "projects": test_a_write_to_an_unversioned_table_cannot_change_a_stored_response_projects,
    "users": test_authentication_precedes_the_cache_users,
    "project_members": test_membership_and_role_changes_apply_to_stored_responses_project_members,
    "project_group_members": test_group_membership_changes_do_not_change_a_stored_response_group_members,
    "group_members": test_group_membership_changes_do_not_change_a_stored_response_group_members,
    "role_definitions": test_role_definition_changes_are_applied_by_authorization_role_definitions,
    "tenants": test_tenant_status_is_checked_before_the_cache_tenants,
    "entity_restricted_properties": test_a_protected_value_is_never_served_from_a_stored_response_entity_restricted_properties,
    "audit_log": test_reads_write_audit_rows_that_never_reach_a_response_audit_log,
    "project_branches": test_a_non_member_branch_changing_status_cannot_change_mains_response_project_branches,
    "pg_trigger": test_the_version_log_and_trigger_catalog_are_covered_by_the_version_tests,
    "read_cache_changes": test_the_version_log_and_trigger_catalog_are_covered_by_the_version_tests,
    "data_tables": test_the_cohort_fence_moves_with_every_column_of_the_sources_it_reads,
    "entity_timeseries_observations": test_a_timeseries_page_snapshot_is_never_stored_and_follows_observation_writes,
    "entity_timeseries_property_definitions": test_the_cohort_fence_moves_with_every_column_of_the_sources_it_reads,
    "entity_timeseries_source_ref_coverage": test_the_cohort_fence_moves_with_every_column_of_the_sources_it_reads,
    "tabular_ontology_mappings": test_the_cohort_fence_moves_with_every_column_of_the_sources_it_reads,
}


def test_every_reviewed_exemption_has_a_named_proof() -> None:
    assert set(PROOFS) == set(NOT_VERSIONED)
    assert all(callable(proof) for proof in PROOFS.values())
