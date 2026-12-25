from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.publishing.network import NetworkPublishAdapter
from backend.core.publishing.service import MAX_PAYLOAD_BYTES, PayloadTooLargeError, publish
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.tests.unit.publishing.network_adapter_helpers import (
    seed_edge_table,
    seed_mapping,
    seed_node_table,
)

pytestmark = pytest.mark.integration


class TestPayloadSizeGuard:
    def test_oversized_payload_raises_payload_too_large(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        node_dt = seed_node_table(db_session, project)
        edge_dt = seed_edge_table(db_session, project)
        mapping = seed_mapping(db_session, project, node_dt, edge_dt)

        giant = "x" * (MAX_PAYLOAD_BYTES + 1024)

        def _oversize(
            self: NetworkPublishAdapter,
            session: Session,
            source_id: uuid.UUID,
            *,
            project_id: uuid.UUID,
            source_version_id: uuid.UUID | None = None,
            actor: AuthUser | None = None,
        ) -> tuple[dict[str, Any], str]:
            return ({"blob": giant}, "huge network")

        monkeypatch.setattr(NetworkPublishAdapter, "build_snapshot", _oversize)

        with pytest.raises(PayloadTooLargeError):
            publish(
                db_session,
                project_id=project.id,
                source_type="network",
                source_id=mapping.id,
                user_id=admin_user.id,
                visibility="org",
                label="Oversized",
            )
