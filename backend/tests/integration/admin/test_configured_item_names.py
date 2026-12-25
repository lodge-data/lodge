"""A lost chosen file is named from what Lodge holds for it, with the login that lost it.

Google names nothing it refuses, and a connection's settings store its files by
id. The name comes from the connection's last sync summary, the documents it
made, or the tables it made from a sheet, read from the real tables.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.connectors.runtime.configured_items import (
    UNKNOWN_LOGIN,
    connection_login,
    saved_item_names,
)
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.access.users import User
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration


def _user(session: Session, email: str) -> User:
    user = User(email=email, display_name="Owner", tenant_id=DEFAULT_TEST_TENANT_ID)
    session.add(user)
    session.commit()
    return user


@pytest.fixture
def owner(db_session: Session) -> User:
    return _user(db_session, f"{uuid.uuid4().hex}@example.test")


@pytest.fixture
def project(db_session: Session, owner: User) -> Project:
    project = Project(name="Operations", tenant_id=DEFAULT_TEST_TENANT_ID, owner_id=owner.id)
    db_session.add(project)
    db_session.commit()
    return project


def _connection(
    session: Session, project: Project, *, account_owner: User | None, saved_by: User | None
) -> ConnectorConfig:
    account_id = None
    if account_owner is not None:
        account = ConnectorAccount(
            tenant_id=DEFAULT_TEST_TENANT_ID,
            owner_user_id=account_owner.id,
            connector_type="google_drive",
            display_name="Google Drive",
            audience="projects",
            project_ids=[str(project.id)],
            credentials_encrypted=encrypt_credentials({"refresh_token": "r"}),
        )
        session.add(account)
        session.commit()
        account_id = account.id
    connector = ConnectorConfig(
        tenant_id=DEFAULT_TEST_TENANT_ID,
        project_id=project.id,
        account_id=account_id,
        credentials_saved_by=saved_by.id if saved_by else None,
        connector_type="google_drive",
        display_name="Staff Access (Google Sheet)",
        credentials_encrypted=encrypt_credentials({}),
        config_json={},
        last_sync_summary={
            "chosen_names": {"from-summary": "Roster"},
            "skipped_items": [{"kind": "file", "item": "skipped-before", "label": "Pipeline"}],
        },
    )
    session.add(connector)
    session.commit()
    return connector


def test_names_come_from_the_summary_documents_and_sheet_tables(
    db_session: Session, project: Project, owner: User
) -> None:
    connector = _connection(db_session, project, account_owner=owner, saved_by=None)
    db_session.add(
        Document(
            tenant_id=DEFAULT_TEST_TENANT_ID,
            project_id=project.id,
            connector_config_id=connector.id,
            title="Contract terms.pdf",
            source_path="as-document",
        )
    )
    for tab in ("Access Grid", "Level Notes"):
        db_session.add(
            DataTable(
                tenant_id=DEFAULT_TEST_TENANT_ID,
                project_id=project.id,
                connector_config_id=connector.id,
                display_name=f"Staff Access - {tab}",
                pg_table_name=f"dt_{uuid.uuid4().hex}",
                source_filename=f"2026_01_05_Acme_Staff_Access.xlsx#{tab}",
                source_path=f"as-sheet#sheet={tab}",
            )
        )
    db_session.commit()

    names = saved_item_names(
        db_session,
        connector,
        ["from-summary", "skipped-before", "as-document", "as-sheet", "unknown"],
    )

    assert names == {
        "from-summary": "Roster",
        "skipped-before": "Pipeline",
        "as-document": "Contract terms.pdf",
        "as-sheet": "2026_01_05_Acme_Staff_Access.xlsx",
    }


def test_another_connections_sheet_lends_no_name(
    db_session: Session, project: Project, owner: User
) -> None:
    connector = _connection(db_session, project, account_owner=owner, saved_by=None)
    other = _connection(db_session, project, account_owner=owner, saved_by=None)
    db_session.add(
        DataTable(
            tenant_id=DEFAULT_TEST_TENANT_ID,
            project_id=project.id,
            connector_config_id=other.id,
            display_name="Other",
            pg_table_name=f"dt_{uuid.uuid4().hex}",
            source_filename="Other.xlsx#Tab",
            source_path="shared-id#sheet=Tab",
        )
    )
    db_session.commit()

    assert saved_item_names(db_session, connector, ["shared-id"]) == {}


def test_an_underscore_in_an_id_matches_only_itself(
    db_session: Session, project: Project, owner: User
) -> None:
    connector = _connection(db_session, project, account_owner=owner, saved_by=None)
    db_session.add(
        DataTable(
            tenant_id=DEFAULT_TEST_TENANT_ID,
            project_id=project.id,
            connector_config_id=connector.id,
            display_name="Lookalike",
            pg_table_name=f"dt_{uuid.uuid4().hex}",
            source_filename="Lookalike.xlsx#Tab",
            source_path="1aX#sheet=Tab",
        )
    )
    db_session.commit()

    assert saved_item_names(db_session, connector, ["1_X"]) == {}


def test_the_login_is_the_saved_logins_owner_or_whoever_saved_the_key(
    db_session: Session, project: Project, owner: User
) -> None:
    saver = _user(db_session, f"saver-{uuid.uuid4().hex}@example.test")

    with_account = _connection(db_session, project, account_owner=owner, saved_by=saver)
    with_key = _connection(db_session, project, account_owner=None, saved_by=saver)
    unrecorded = _connection(db_session, project, account_owner=None, saved_by=None)

    assert connection_login(db_session, with_account) == owner.email
    assert connection_login(db_session, with_key) == saver.email
    assert connection_login(db_session, unrecorded) == UNKNOWN_LOGIN


def test_the_login_is_the_provider_account_when_lodge_has_learned_it(
    db_session: Session, project: Project, owner: User
) -> None:
    from backend.models.connectors.accounts import ConnectorAccount

    with_account = _connection(db_session, project, account_owner=owner, saved_by=None)
    account = db_session.get(ConnectorAccount, with_account.account_id)
    assert account is not None
    account.provider_login = "drive-reader@example.test"
    with_key = _connection(db_session, project, account_owner=None, saved_by=owner)
    with_key.provider_login = "key-holder@example.test"
    db_session.commit()

    assert connection_login(db_session, with_account) == "drive-reader@example.test"
    assert connection_login(db_session, with_key) == "key-holder@example.test"
