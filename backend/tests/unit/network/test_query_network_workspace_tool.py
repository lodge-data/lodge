"""Unit tests for QueryNetworkWorkspaceTool.

The schema/name tests are pure unit tests (no DB). The execute tests
use the savepoint-based db_session from conftest and require a running
Postgres (testcontainers or TEST_DATABASE_URL), so they are marked
integration.
"""

from __future__ import annotations

import uuid

import pytest

from backend.core.agent.query_tools import QueryNetworkWorkspaceTool


@pytest.mark.unit
class TestQueryNetworkWorkspaceToolSchema:
    """Pure unit tests -- no DB required."""

    def test_name(self):
        tool = QueryNetworkWorkspaceTool(uuid.uuid4(), session_factory=lambda: None)
        assert tool.name() == "query_network_workspace"

    def test_schema_structure(self):
        tool = QueryNetworkWorkspaceTool(uuid.uuid4(), session_factory=lambda: None)
        schema = tool.schema()
        assert schema["name"] == "query_network_workspace"
        assert "parameters" in schema
        assert "description" in schema
        assert "network workspace" in schema["description"].lower()


@pytest.mark.integration
class TestQueryNetworkWorkspaceToolExecute:
    """Integration tests that touch the database."""

    @staticmethod
    def _make_conversation(db_session, user_id, project_id):
        from backend.models.communications.conversations import Conversation

        conv = Conversation(
            id=uuid.uuid4(),
            project_id=project_id,
            user_id=user_id,
            title="test",
        )
        db_session.add(conv)
        db_session.commit()
        db_session.refresh(conv)
        return conv

    @staticmethod
    def _add_message(db_session, conversation_id, role="assistant", content="hello", metadata=None):
        from backend.models.communications.conversations import Message

        msg = Message(
            conversation_id=conversation_id,
            role=role,
            content=content,
            metadata_json=metadata,
        )
        db_session.add(msg)
        db_session.commit()
        db_session.refresh(msg)
        return msg

    def test_no_messages_returns_not_open(self, db_session, session_factory, project, admin_user):
        conv = self._make_conversation(db_session, admin_user.id, project.id)
        tool = QueryNetworkWorkspaceTool(conv.id, session_factory)
        result = tool._execute_sync({})
        assert result == {"is_open": False}

    def test_no_workspace_state_returns_not_open(
        self, db_session, session_factory, project, admin_user
    ):
        conv = self._make_conversation(db_session, admin_user.id, project.id)
        self._add_message(db_session, conv.id, role="assistant", metadata={"some_key": "value"})
        tool = QueryNetworkWorkspaceTool(conv.id, session_factory)
        result = tool._execute_sync({})
        assert result == {"is_open": False}

    def test_reads_workspace_state(self, db_session, session_factory, project, admin_user):
        conv = self._make_conversation(db_session, admin_user.id, project.id)
        ws = {
            "entity_types": ["person", "organization"],
            "relationship_types": ["works_at"],
            "min_mention_count": 3,
            "max_nodes": 200,
            "center_entity_id": "abc-123",
            "hops": 2,
            "node_size": "connections",
            "color_mode": "community",
            "selected_entity_id": "def-456",
            "node_count": 42,
            "edge_count": 87,
        }
        self._add_message(db_session, conv.id, role="assistant", metadata={"workspace_state": ws})
        tool = QueryNetworkWorkspaceTool(conv.id, session_factory)
        result = tool._execute_sync({})

        assert result["is_open"] is True
        assert result["entity_types"] == ["person", "organization"]
        assert result["relationship_types"] == ["works_at"]
        assert result["min_mention_count"] == 3
        assert result["max_nodes"] == 200
        assert result["center_entity_id"] == "abc-123"
        assert result["hops"] == 2
        assert result["node_size"] == "connections"
        assert result["color_mode"] == "community"
        assert result["selected_entity_id"] == "def-456"
        assert result["node_count"] == 42
        assert result["edge_count"] == 87

    def test_defaults_for_missing_fields(self, db_session, session_factory, project, admin_user):
        conv = self._make_conversation(db_session, admin_user.id, project.id)
        self._add_message(
            db_session,
            conv.id,
            role="assistant",
            metadata={"workspace_state": {"entity_types": ["person"]}},
        )
        tool = QueryNetworkWorkspaceTool(conv.id, session_factory)
        result = tool._execute_sync({})

        assert result["is_open"] is True
        assert result["entity_types"] == ["person"]
        assert result["min_mention_count"] == 1
        assert result["max_nodes"] == 500
        assert result["hops"] == 1
        assert result["node_size"] == "uniform"
        assert result["color_mode"] == "entity_type"
        assert result["node_count"] == 0
        assert result["edge_count"] == 0

    def test_legacy_size_metric_maps_to_node_size(
        self, db_session, session_factory, project, admin_user
    ):
        """States saved before node_size carry size_metric. Its old pagerank
        default cannot be told from "never chose", so it reads as uniform;
        any other legacy value was an explicit choice and is kept."""
        for legacy, expected in (
            ("pagerank", "uniform"),
            ("degree", "connections"),
            ("betweenness", "betweenness"),
        ):
            conv = self._make_conversation(db_session, admin_user.id, project.id)
            tool = QueryNetworkWorkspaceTool(conv.id, session_factory)
            self._add_message(
                db_session,
                conv.id,
                role="assistant",
                metadata={"workspace_state": {"size_metric": legacy}},
            )
            assert tool._execute_sync({})["node_size"] == expected

    def test_reads_latest_message(self, db_session, session_factory, project, admin_user):
        conv = self._make_conversation(db_session, admin_user.id, project.id)
        self._add_message(
            db_session,
            conv.id,
            role="assistant",
            metadata={"workspace_state": {"max_nodes": 100}},
        )
        self._add_message(
            db_session,
            conv.id,
            role="assistant",
            metadata={"workspace_state": {"max_nodes": 999}},
        )
        tool = QueryNetworkWorkspaceTool(conv.id, session_factory)
        result = tool._execute_sync({})
        assert result["max_nodes"] == 999

    def test_ignores_user_messages(self, db_session, session_factory, project, admin_user):
        conv = self._make_conversation(db_session, admin_user.id, project.id)
        self._add_message(
            db_session,
            conv.id,
            role="user",
            metadata={"workspace_state": {"max_nodes": 100}},
        )
        tool = QueryNetworkWorkspaceTool(conv.id, session_factory)
        result = tool._execute_sync({})
        assert result == {"is_open": False}
