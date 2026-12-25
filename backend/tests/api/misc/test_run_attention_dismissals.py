"""Failing tasks can be dismissed until they fail again, and old ones stop counting."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.assets.materializations import AssetMaterialization
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.run_attention_dismissals import RunAttentionDismissal
from backend.models.tables.data_tables import DataTable
from backend.models.tenants.tenants import Tenant
from backend.modules.permissions import add_member
from backend.tests.api.misc.test_run_attention import NOW, _attention, _connector, _sync

pytestmark = pytest.mark.integration


def _post(client: TestClient, project: Project, action: str, keys: list[str]) -> Any:
    return client.post(
        f"/api/projects/{project.id}/activity/run-health/attention/{action}",
        json={"source_keys": keys},
    )


def _states(client: TestClient, project: Project) -> dict[str, str]:
    return {row["source_key"]: row["state"] for row in _attention(client, project)["items"]}


def test_a_dismissed_failure_returns_when_the_source_fails_again(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    connector = _connector(db_session, project)
    db_session.add(_sync(project, admin_user, connector, "failed", NOW - timedelta(hours=2)))
    db_session.commit()
    key = f"connection:{connector.id}"
    assert _states(admin_client, project) == {key: "active"}

    response = _post(admin_client, project, "dismiss", [key])
    assert response.status_code == 200, response.text
    assert response.json() == {"changed": 1}
    assert _states(admin_client, project) == {key: "dismissed"}
    [row] = db_session.query(RunAttentionDismissal).all()
    assert row.dismissed_by_user_id == admin_user.id
    assert row.checkout_branch_id is None

    db_session.add(_sync(project, admin_user, connector, "failed", NOW - timedelta(minutes=5)))
    db_session.commit()
    assert _states(admin_client, project) == {key: "active"}


def test_a_disconnected_connection_with_no_run_can_be_dismissed(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    connector = _connector(db_session, project, status="disconnected")
    db_session.commit()
    key = f"connection:{connector.id}"

    assert _post(admin_client, project, "dismiss", [key]).json() == {"changed": 1}
    assert _states(admin_client, project) == {key: "dismissed"}

    # A failed sync gives the source a run and a time, so it shows again.
    db_session.add(_sync(project, admin_user, connector, "failed", NOW))
    db_session.commit()
    assert _states(admin_client, project) == {key: "active"}


def test_restoring_a_dismissal_counts_the_failure_again(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    connector = _connector(db_session, project)
    db_session.add(_sync(project, admin_user, connector, "failed", NOW))
    db_session.commit()
    key = f"connection:{connector.id}"
    _post(admin_client, project, "dismiss", [key])

    response = _post(admin_client, project, "restore", [key])
    assert response.json() == {"changed": 1}
    assert _states(admin_client, project) == {key: "active"}


def test_a_source_that_has_not_run_for_the_stale_window_is_older(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    from backend.config import settings

    stale, fresh = _connector(db_session, project), _connector(db_session, project)
    window = timedelta(days=settings.run_attention_stale_after_days)
    db_session.add_all(
        [
            _sync(project, admin_user, stale, "failed", NOW - window - timedelta(hours=1)),
            _sync(project, admin_user, fresh, "failed", NOW - window + timedelta(hours=1)),
        ]
    )
    db_session.commit()

    body = _attention(admin_client, project)
    assert body["stale_after_days"] == settings.run_attention_stale_after_days
    assert _states(admin_client, project) == {
        f"connection:{stale.id}": "older",
        f"connection:{fresh.id}": "active",
    }


def test_a_newer_run_through_the_mapping_supersedes_an_old_data_map_failure(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Roster",
        pg_table_name=f"data_{project.id.hex[:8]}_attention_roster",
        row_count=1,
    )
    db_session.add(table)
    db_session.flush()

    def projection(status: str, hours_ago: int, **values: Any) -> OntologyProjectionRun:
        return OntologyProjectionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            status=status,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            projector_id="test",
            write_scope="test",
            failure_summary="Ontology contract incomplete" if status == "blocked" else None,
            created_at=NOW - timedelta(hours=hours_ago),
            **values,
        )

    db_session.add(projection("blocked", 3))
    db_session.commit()
    [item] = _attention(admin_client, project)["items"]
    assert (item["kind"], item["label"]) == ("projection", "Roster")
    assert item["reason"] == "Ontology contract incomplete"

    # The table's mapping ran later and its own Data Map step completed.
    materialization = AssetMaterialization(
        tenant_id=project.tenant_id,
        project_id=project.id,
        asset_kind="datatable",
        asset_id=table.id,
        emitted_at=NOW - timedelta(hours=1),
    )
    db_session.add(materialization)
    db_session.flush()
    db_session.add(projection("completed", 1, source_materialization_id=materialization.id))
    db_session.commit()

    assert _attention(admin_client, project)["items"] == []


def test_a_viewer_sees_the_list_but_cannot_dismiss(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    normal_user: User,
) -> None:
    connector = _connector(db_session, project)
    db_session.add(_sync(project, admin_user, connector, "failed", NOW))
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    db_session.commit()
    key = f"connection:{connector.id}"

    viewer = user_client.get(f"/api/projects/{project.id}/activity/run-health/attention")
    assert viewer.status_code == 200, viewer.text
    assert viewer.json()["can_dismiss"] is False
    assert _post(user_client, project, "dismiss", [key]).status_code == 404
    assert _post(user_client, project, "restore", [key]).status_code == 404
    assert db_session.query(RunAttentionDismissal).count() == 0


def test_an_editor_can_dismiss(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    normal_user: User,
) -> None:
    connector = _connector(db_session, project)
    db_session.add(_sync(project, admin_user, connector, "failed", NOW))
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="editor")
    db_session.commit()
    key = f"connection:{connector.id}"

    assert _attention(user_client, project)["can_dismiss"] is True
    response = _post(user_client, project, "dismiss", [key])
    assert response.status_code == 200, response.text
    assert _states(user_client, project) == {key: "dismissed"}


def test_dismissals_stay_in_their_project_and_tenant(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    tenant = Tenant(id=uuid.uuid4(), name="Other", slug=f"other-{uuid.uuid4().hex[:8]}")
    db_session.add(tenant)
    db_session.flush()
    sibling = Project(tenant_id=project.tenant_id, name="Sibling", owner_id=admin_user.id)
    foreign = Project(tenant_id=tenant.id, name="Foreign", owner_id=admin_user.id)
    db_session.add_all([sibling, foreign])
    db_session.flush()
    connector = _connector(db_session, project)
    sibling_connector = _connector(db_session, sibling)
    db_session.add_all(
        [
            _sync(project, admin_user, connector, "failed", NOW),
            _sync(sibling, admin_user, sibling_connector, "failed", NOW),
        ]
    )
    key = f"connection:{connector.id}"
    # Another tenant's dismissal row naming this project's source changes nothing.
    db_session.add(
        RunAttentionDismissal(
            tenant_id=tenant.id,
            project_id=project.id,
            source_key=key,
            dismissed_through=NOW + timedelta(days=1),
        )
    )
    db_session.commit()

    assert _states(admin_client, project) == {key: "active"}
    # A key from the sibling project is not in this project's list: nothing changes.
    sibling_key = f"connection:{sibling_connector.id}"
    assert _post(admin_client, project, "dismiss", [sibling_key]).json() == {"changed": 0}
    assert _states(admin_client, sibling) == {sibling_key: "active"}

    assert _post(admin_client, project, "dismiss", [key]).json() == {"changed": 1}
    assert _states(admin_client, project) == {key: "dismissed"}
    assert _states(admin_client, sibling) == {sibling_key: "active"}


def test_a_branch_dismissal_does_not_hide_the_failure_on_main(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    from backend.models.project_branches import ProjectBranch

    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Working")
    db_session.add(branch)
    connector = _connector(db_session, project)
    db_session.add(_sync(project, admin_user, connector, "failed", NOW))
    db_session.commit()
    key = f"connection:{connector.id}"
    db_session.add(
        RunAttentionDismissal(
            tenant_id=project.tenant_id,
            project_id=project.id,
            checkout_branch_id=branch.id,
            source_key=key,
            dismissed_through=NOW + timedelta(days=1),
        )
    )
    db_session.commit()

    assert _states(admin_client, project) == {key: "active"}


def test_dismiss_rejects_an_empty_or_oversized_key(
    admin_client: TestClient, project: Project
) -> None:
    assert _post(admin_client, project, "dismiss", []).status_code == 422
    assert _post(admin_client, project, "dismiss", [""]).status_code == 422
    assert _post(admin_client, project, "dismiss", ["x" * 201]).status_code == 422
