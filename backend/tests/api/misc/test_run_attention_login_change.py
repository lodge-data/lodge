"""Run health names a switch of account as the reason a connection lost its items.

A login switched from info@ to sgrove@ can no longer open the sheets shared
only with info@. Each would otherwise read as deleted or moved; Run health says
once that they are not shared with the account the login now uses, that they
were last read as the earlier one, and which account to sign in as.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration

NOW = datetime.now(timezone.utc)
BEFORE = "info@example.com"
AFTER = "sgrove@example.com"


def _attention(client: TestClient, project: Project) -> list[dict[str, Any]]:
    response = client.get(f"/api/projects/{project.id}/activity/run-health/attention")
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


def _switched_login(
    db_session: Session, project: Project, owner: User, **values: Any
) -> ConnectorAccount:
    account = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=owner.id,
        connector_type="google_drive",
        display_name="Drive",
        audience="projects",
        project_ids=[str(project.id)],
        credentials_encrypted="fixture",
        status="active",
        **{"provider_login": AFTER, "previous_provider_login": BEFORE, **values},
    )
    db_session.add(account)
    db_session.flush()
    return account


def _connection(
    db_session: Session, project: Project, account: ConnectorAccount, **values: Any
) -> ConnectorConfig:
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="google_drive",
        display_name="Drive",
        credentials_encrypted="",
        account_id=account.id,
        **values,
    )
    db_session.add(connector)
    db_session.flush()
    return connector


def _sync(
    project: Project, user: User, connector: ConnectorConfig, status: str, **values: Any
) -> IngestionJob:
    return IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        started_by=user.id,
        connector_id=connector.id,
        job_type="connector_sync",
        status=status,
        created_at=NOW,
        **values,
    )


def _skipped(name: str, login: str) -> dict[str, str]:
    return {
        "kind": "file",
        "item": f"id-{name}",
        "label": name,
        "reason": f"It was deleted, moved, or is no longer shared with {login}.",
        "login": login,
    }


def test_items_lost_to_a_switch_of_account_are_counted_in_one_sentence(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    account = _switched_login(db_session, project, admin_user)
    skipped = [_skipped(f"Roster {n}", AFTER) for n in range(12)]
    connector = _connection(
        db_session, project, account, last_sync_summary={"skipped_items": skipped}
    )
    db_session.add(_sync(project, admin_user, connector, "complete"))
    db_session.commit()

    [item] = _attention(admin_client, project)

    assert item["reason"] == (
        f"12 files aren't shared with {AFTER}, the account this login now uses. "
        f"They were last read as {BEFORE}. Sign in as {BEFORE} again, or pick replacements."
    )
    assert item["sign_in_as"] == BEFORE
    assert item["failed_items"] == 12


def test_other_skipped_items_are_still_listed_by_name(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    account = _switched_login(db_session, project, admin_user)
    gone = {"kind": "file", "item": "id-old", "label": "Old plan", "reason": "It was deleted."}
    skipped = [_skipped("Roster", AFTER), gone]
    connector = _connection(
        db_session, project, account, last_sync_summary={"skipped_items": skipped}
    )
    db_session.add(_sync(project, admin_user, connector, "complete"))
    db_session.commit()

    [item] = _attention(admin_client, project)

    assert item["reason"].startswith(f"1 file isn't shared with {AFTER}")
    assert item["reason"].endswith("The last sync skipped file Old plan. It was deleted.")


def test_skips_without_a_switch_of_account_read_as_before(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    account = _switched_login(db_session, project, admin_user, previous_provider_login=None)
    skipped = [_skipped("Roster", AFTER)]
    connector = _connection(
        db_session, project, account, last_sync_summary={"skipped_items": skipped}
    )
    db_session.add(_sync(project, admin_user, connector, "complete"))
    db_session.commit()

    [item] = _attention(admin_client, project)

    assert item["reason"].startswith("The last sync skipped file Roster.")
    assert item["sign_in_as"] is None


def test_a_folder_not_found_stop_after_a_switch_names_the_switch(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    account = _switched_login(db_session, project, admin_user)
    connector = _connection(
        db_session,
        project,
        account,
        status="error",
        last_error_kind="folder_not_found",
        last_error_at=NOW,
        consecutive_failures=1,
    )
    stored = "Connector sync failed: folder_not_found -- File not found: 1AbC"
    db_session.add(_sync(project, admin_user, connector, "failed", error_message=stored))
    db_session.commit()

    [item] = _attention(admin_client, project)

    assert item["reason"] == (
        f"The items this connection reads aren't shared with {AFTER}, the account this "
        f"login now uses. They were last read as {BEFORE}. "
        f"Sign in as {BEFORE} again, or pick replacements."
    )
    assert item["detail"] == stored
    assert item["sign_in_as"] == BEFORE


def test_a_revoked_sign_in_after_a_switch_keeps_its_own_reason(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    account = _switched_login(db_session, project, admin_user)
    _connection(
        db_session,
        project,
        account,
        status="error",
        last_error_kind="auth_revoked",
        last_error_at=NOW,
        consecutive_failures=1,
    )
    db_session.commit()

    [item] = _attention(admin_client, project)

    assert item["sign_in_as"] is None
    assert item["needs_reconnect"] is True
