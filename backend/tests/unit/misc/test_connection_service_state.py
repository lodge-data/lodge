"""A connection's in-service rule reads the same in Python and in SQL."""

import uuid

import pytest
from sqlmodel import col, select

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.connectors.service_state import connection_in_service, in_service_clause
from backend.models.connectors.configs import ConnectorConfig

STATES = [
    ("active", None, True),
    ("active", "rate_limited", True),
    ("error", "rate_limited", True),
    ("error", "upstream_5xx", True),
    ("error", "network", True),
    ("error", "unknown", True),
    ("error", "permission_drift", False),
    ("error", "auth_revoked", False),
    ("error", "config_invalid", False),
    ("error", None, False),
    ("disconnected", None, False),
    ("configuration_required", None, False),
]


@pytest.mark.parametrize(("status", "kind", "expected"), STATES)
def test_a_connection_is_in_service_unless_something_only_a_person_can_fix_holds_it(
    status, kind, expected
):
    assert connection_in_service(status, kind) is expected


def test_the_sql_condition_selects_exactly_the_connections_in_service(db_session, project):
    expected_by_id = {}
    for status, kind, expected in STATES:
        row = ConnectorConfig(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            connector_type="http_dataset",
            credentials_encrypted=encrypt_credentials({}),
            status=status,
            last_error_kind=kind,
        )
        db_session.add(row)
        expected_by_id[row.id] = expected
    db_session.flush()

    selected = set(
        db_session.exec(
            select(ConnectorConfig.id).where(
                col(ConnectorConfig.id).in_(expected_by_id), in_service_clause()
            )
        ).all()
    )

    assert selected == {row_id for row_id, expected in expected_by_id.items() if expected}
