"""Tests for asset lineage trace."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.access.users import User
from backend.models.assets.edges import EmitterEnvelope
from backend.models.assets.materializations import AssetMaterialization
from backend.models.base import utcnow
from backend.models.communications.conversations import Conversation
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.modules.permissions import add_member
from backend.tests.api.apps.asset_lineage_helpers import (
    seed_document,
    seed_historical_edge,
    seed_project,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_main_lineage_accepts_the_emitters_own_cross_branch_conversation(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    target = seed_document(db_session, project, "cross-branch-output.txt")
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"conversation-{uuid.uuid4()}",
    )
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id):
        conversation = Conversation(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            user_id=admin_user.id,
            title="Cross-branch generation",
        )
        db_session.add(conversation)
        db_session.commit()

    emitter = EmitterEnvelope(
        emitter_kind="agent",
        user_id=admin_user.id,
        conversation_id=conversation.id,
    )
    edge = record_edge(
        db_session,
        upstream_kind=AssetKind.CONVERSATION,
        upstream_id=conversation.id,
        downstream_kind=AssetKind.DOCUMENT,
        downstream_id=target.id,
        edge_type="produces",
        emitter=emitter,
    )
    assert edge.project_branch_id is None

    with pytest.raises(ValueError, match="existing endpoint assets"):
        record_edge(
            db_session,
            upstream_kind=AssetKind.CONVERSATION,
            upstream_id=conversation.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=target.id,
            edge_type="references",
            emitter=EmitterEnvelope(
                emitter_kind="agent",
                user_id=uuid.uuid4(),
                conversation_id=conversation.id,
            ),
        )


class TestTraceEndpoint:
    def _codes(self, body: dict) -> set[str]:
        return {status["code"] for status in body["statuses"]}

    def test_explain_filters_by_target_locator_and_returns_edge_evidence(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        source = seed_document(db_session, project, "trace-source.txt")
        answer = seed_document(db_session, project, "trace-answer.txt")
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=source.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=answer.id,
            edge_type="quotes_from",
            locator={"paragraph_id": 4},
            downstream_locator={"paragraph_id": 9},
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{answer.id}/explain",
            params={"locator": '{"paragraph_id":9}', "depth": 2},
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert "complete_path" in self._codes(body)
        assert len(body["edges"]) == 1
        edge = body["edges"][0]
        assert edge["evidence"]["source_locator"] == {"paragraph_id": 4}
        assert edge["evidence"]["target_locator"] == {"paragraph_id": 9}

    def test_explain_reports_missing_producer_for_unmatched_locator(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        source = seed_document(db_session, project, "trace-source-miss.txt")
        answer = seed_document(db_session, project, "trace-answer-miss.txt")
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=source.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=answer.id,
            edge_type="quotes_from",
            locator={"paragraph_id": 4},
            edge_metadata={"target_locator": {"paragraph_id": 9}},
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{answer.id}/explain",
            params={"locator": '{"paragraph_id":10}', "depth": 2},
        )

        assert res.status_code == 200, res.text
        body = res.json()
        codes = self._codes(body)
        assert "partial_path" in codes
        assert "missing_producer" in codes
        assert body["edges"] == []

    def test_trace_redacts_conversation_node_and_chat_link_for_non_owner_member(
        self,
        user_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
        normal_user: User,
    ) -> None:
        source = seed_document(db_session, project, "trace-conversation-source.txt")
        conversation = Conversation(
            project_id=project.id,
            user_id=admin_user.id,
            title="Owner-only trace chat",
        )
        db_session.add(conversation)
        db_session.commit()
        db_session.refresh(conversation)
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=source.id,
            downstream_kind=AssetKind.CONVERSATION,
            downstream_id=conversation.id,
            edge_type="cites",
            emitter=EmitterEnvelope(
                emitter_kind="agent",
                user_id=admin_user.id,
                conversation_id=conversation.id,
            ),
        )
        add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
        db_session.commit()

        res = user_client.get(
            f"/api/assets/document/{source.id}/trace",
            params={"direction": "downstream", "depth": 1},
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert {node["id"] for node in body["nodes"]} == {str(source.id)}
        assert body["edges"] == []
        assert str(conversation.id) not in res.text
        assert conversation.title not in res.text

    def test_impact_walks_multi_hop_downstream(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        source = seed_document(db_session, project, "impact-source.txt")
        middle = seed_document(db_session, project, "impact-middle.txt")
        output = seed_document(db_session, project, "impact-output.txt")
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=source.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=middle.id,
            edge_type="derived_from",
        )
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=middle.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=output.id,
            edge_type="derived_from",
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{source.id}/impact",
            params={"depth": 5},
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert {node["id"] for node in body["nodes"]} == {
            str(source.id),
            str(middle.id),
            str(output.id),
        }
        assert {edge["downstream_id"] for edge in body["edges"]} == {
            str(middle.id),
            str(output.id),
        }

    def test_trace_reports_depth_and_node_limits(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        a = seed_document(db_session, project, "limit-a.txt")
        b = seed_document(db_session, project, "limit-b.txt")
        c = seed_document(db_session, project, "limit-c.txt")
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=a.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=b.id,
            edge_type="derived_from",
        )
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=b.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=c.id,
            edge_type="derived_from",
        )
        db_session.commit()

        depth_res = admin_client.get(
            f"/api/assets/document/{a.id}/trace",
            params={"direction": "downstream", "depth": 1},
        )
        node_res = admin_client.get(
            f"/api/assets/document/{a.id}/trace",
            params={"direction": "downstream", "depth": 5, "max_nodes": 2},
        )

        assert depth_res.status_code == 200, depth_res.text
        depth_codes = self._codes(depth_res.json())
        assert "partial_path" in depth_codes
        assert "depth_limit" in depth_codes
        assert depth_res.json()["limits"]["depth_limit_reached"] is True
        assert node_res.status_code == 200, node_res.text
        assert "node_limit" in self._codes(node_res.json())
        assert node_res.json()["limits"]["node_limit_reached"] is True

    def test_trace_reports_cycle_without_expanding_forever(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        a = seed_document(db_session, project, "trace-cycle-a.txt")
        b = seed_document(db_session, project, "trace-cycle-b.txt")
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=a.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=b.id,
            edge_type="derived_from",
        )
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=b.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=a.id,
            edge_type="produces",
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{a.id}/trace",
            params={"direction": "downstream", "depth": 5},
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert "cycle" in self._codes(body)
        assert {node["id"] for node in body["nodes"]} == {str(a.id), str(b.id)}

    def test_trace_withholds_a_hop_in_a_project_the_caller_cannot_open(
        self,
        user_client: TestClient,
        admin_user: User,
        normal_user: User,
        db_session: Session,
    ) -> None:
        mine = seed_project(db_session, normal_user, "trace-mine")
        theirs = seed_project(db_session, admin_user, "trace-theirs")
        origin = seed_document(db_session, mine, "trace-origin.txt")
        hidden = seed_document(db_session, theirs, "trace-hidden.txt")
        seed_historical_edge(
            db_session,
            tenant_id=mine.tenant_id,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=hidden.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=origin.id,
            edge_type="derived_from",
        )
        db_session.commit()

        res = user_client.get(
            f"/api/assets/document/{origin.id}/trace",
            params={"direction": "upstream", "depth": 2},
        )

        # Row security withholds an edge unless both its ends are readable, so the
        # trace does not even say that something was withheld.
        assert res.status_code == 200, res.text
        body = res.json()
        assert [node["id"] for node in body["nodes"]] == [str(origin.id)]
        assert body["edges"] == []
        assert str(hidden.id) not in res.text

    def test_trace_withholds_an_edge_to_an_asset_that_no_longer_exists(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        origin = seed_document(db_session, project, "trace-deleted-origin.txt")
        ghost_id = uuid.uuid4()
        seed_historical_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=ghost_id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=origin.id,
            edge_type="derived_from",
            tenant_id=project.tenant_id,
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{origin.id}/trace",
            params={"direction": "upstream", "depth": 2},
        )

        # Nobody can read a missing end, so this edge is withheld the same way.
        assert res.status_code == 200, res.text
        body = res.json()
        assert [node["id"] for node in body["nodes"]] == [str(origin.id)]
        assert str(ghost_id) not in res.text

    def test_trace_reports_stale_segments(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        source = seed_document(db_session, project, "trace-stale-source.txt")
        derived = seed_document(db_session, project, "trace-stale-derived.txt")
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=source.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=derived.id,
            edge_type="derived_from",
        )
        now = utcnow()
        db_session.add(
            AssetMaterialization(
                tenant_id=project.tenant_id,
                asset_kind=AssetKind.DOCUMENT.value,
                asset_id=derived.id,
                emitted_at=now - timedelta(days=1),
            )
        )
        db_session.add(
            AssetMaterialization(
                tenant_id=project.tenant_id,
                asset_kind=AssetKind.DOCUMENT.value,
                asset_id=source.id,
                emitted_at=now,
            )
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{derived.id}/trace",
            params={"direction": "upstream", "depth": 2},
        )

        assert res.status_code == 200, res.text
        body = res.json()
        derived_node = next(node for node in body["nodes"] if node["id"] == str(derived.id))
        assert derived_node["staleness"] == "stale"
        assert "stale_segment" in self._codes(body)
