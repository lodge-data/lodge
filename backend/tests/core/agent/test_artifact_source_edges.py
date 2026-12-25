"""Artifact source provenance: ledger accumulation and lineage edge writes.

Regression suite for the gap where a delivered artifact carried no edges to
the sources the run consulted (and the 32-ref accumulator trim silently
evicted early sources before that)."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.agent_project_assets import record_artifact_source_edges
from backend.core.agent.loop.runner import AgentLoop
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.communications.conversations import Conversation
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project

pytestmark = pytest.mark.unit


def _loop() -> AgentLoop:
    return AgentLoop("test-key", "test-model", [], "prompt")


def _ref(doc_id: uuid.UUID, *, chunk: int = 0, edge_type: str = "quotes_from") -> dict:
    return {
        "kind": "document",
        "id": str(doc_id),
        "locator": {"chunk_index": chunk},
        "label": f"Doc {chunk}",
        "edge_type": edge_type,
    }


class TestProvenanceLedger:
    def test_retains_every_unique_ref_past_old_trim(self) -> None:
        loop = _loop()
        refs = [_ref(uuid.uuid4(), chunk=i) for i in range(61)]
        for i in range(0, 61, 5):
            loop._record_consulted_refs(refs[i : i + 5])
        assert len(loop.consulted_source_refs) == 61
        assert loop.consulted_source_refs[0] == refs[0]
        assert not loop.consulted_refs_truncated

    def test_dedupes_by_kind_id_locator(self) -> None:
        loop = _loop()
        doc = uuid.uuid4()
        loop._record_consulted_refs([_ref(doc, chunk=1), _ref(doc, chunk=1)])
        loop._record_consulted_refs([_ref(doc, chunk=2)])
        assert len(loop.consulted_source_refs) == 2

    def test_overflow_sets_truncated_flag(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("backend.core.agent.loop.runner.PROVENANCE_REFS_CAP", 3)
        loop = _loop()
        loop._record_consulted_refs([_ref(uuid.uuid4(), chunk=i) for i in range(5)])
        assert len(loop.consulted_source_refs) == 3
        assert loop.consulted_refs_truncated

    def test_early_ref_reaches_claim_citation_source_pool(self) -> None:
        from backend.core.agent._claim_citations import build_claim_citation_payload

        loop = _loop()
        first = _ref(uuid.uuid4(), chunk=0)
        loop._record_consulted_refs([first])
        loop._record_consulted_refs([_ref(uuid.uuid4(), chunk=i) for i in range(1, 61)])
        claims = build_claim_citation_payload(
            "The complaint was filed in 2016.", loop.consulted_source_refs
        )
        assert claims
        assert first in claims[0]["sources"]


class TestDeliveredArtifactCapture:
    def test_captures_materialized_artifact(self) -> None:
        loop = _loop()
        loop._record_delivered_artifact(
            {
                "render_hint": "artifact_materialized",
                "asset": {
                    "asset_kind": "file",
                    "asset_id": str(uuid.uuid4()),
                    "display_name": "Memo",
                    "filename": "memo.docx",
                },
            }
        )
        assert len(loop.delivered_artifacts) == 1
        assert loop.delivered_artifacts[0]["filename"] == "memo.docx"

    def test_dedupes_and_ignores_non_artifact_results(self) -> None:
        loop = _loop()
        asset_id = str(uuid.uuid4())
        result = {
            "render_hint": "artifact_materialized",
            "asset": {"asset_kind": "file", "asset_id": asset_id},
        }
        loop._record_delivered_artifact(result)
        loop._record_delivered_artifact(result)
        loop._record_delivered_artifact({"render_hint": "table", "asset": {}})
        loop._record_delivered_artifact("not a dict")
        assert len(loop.delivered_artifacts) == 1


class TestRecordArtifactSourceEdges:
    def _ensure_project_tenant(self, session: Session, project: Project) -> None:
        if project.tenant_id is not None:
            return
        project.tenant_id = uuid.uuid4()
        session.add(project)
        session.flush()

    def _edges_for(self, session: Session, downstream_id: uuid.UUID) -> list[AssetEdge]:
        return list(
            session.exec(
                select(AssetEdge).where(col(AssetEdge.downstream_id) == downstream_id)
            ).all()
        )

    def _conversation(self, session: Session, user: User, project: Project) -> uuid.UUID:
        conv = Conversation(
            project_id=project.id,
            tenant_id=project.tenant_id,
            user_id=user.id,
            title="Artifact source test",
        )
        session.add(conv)
        session.flush()
        return conv.id

    def _file(self, session: Session, project: Project, name: str = "artifact.txt") -> uuid.UUID:
        row = FileAsset(
            project_id=project.id,
            tenant_id=project.tenant_id,
            name=name,
            filename=name,
            content_type="text/plain",
            size_bytes=1,
            blob_key=f"files/test/{uuid.uuid4()}/{name}",
        )
        session.add(row)
        session.flush()
        return row.id

    def _document(self, session: Session, project: Project, title: str = "Source") -> uuid.UUID:
        row = Document(
            project_id=project.id,
            tenant_id=project.tenant_id,
            title=title,
            source_path=f"/test/{uuid.uuid4()}.txt",
            processing_status="complete",
            chunk_count=10,
        )
        session.add(row)
        session.flush()
        return row.id

    def test_writes_cited_and_consulted_edges(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        self._ensure_project_tenant(db_session, project)
        artifact_id = self._file(db_session, project)
        cited_doc = self._document(db_session, project, "Cited")
        consulted_doc = self._document(db_session, project, "Consulted")
        cited_ref = _ref(cited_doc, chunk=3)
        consulted_ref = _ref(consulted_doc, chunk=7)
        conversation_id = self._conversation(db_session, admin_user, project)

        written = record_artifact_source_edges(
            db_session,
            project_id=project.id,
            conversation_id=conversation_id,
            user_id=admin_user.id,
            model_id="test-model",
            artifacts=[{"asset_kind": "file", "asset_id": str(artifact_id)}],
            source_refs=[cited_ref, consulted_ref],
            claim_citations=[{"claim_id": "claim-1", "sources": [cited_ref]}],
        )
        db_session.flush()

        assert written == 2
        edges = {e.upstream_id: e for e in self._edges_for(db_session, artifact_id)}
        cited_edge = edges[cited_doc]
        consulted_edge = edges[consulted_doc]
        assert cited_edge.edge_type == "quotes_from"
        assert cited_edge.edge_metadata["source_category"] == "cited"
        assert cited_edge.locator == {"chunk_index": 3}
        assert consulted_edge.edge_type == "derived_from"
        assert consulted_edge.edge_metadata["source_category"] == "consulted"
        assert consulted_edge.locator == {"chunk_index": 7}
        assert cited_edge.conversation_id == conversation_id
        assert "provenance_truncated" not in (cited_edge.edge_metadata or {})

    def test_writes_edges_for_supported_tenantless_project(
        self,
        db_session: Session,
        admin_user: User,
        project: Project,
    ) -> None:
        project.tenant_id = None
        db_session.add(project)
        db_session.flush()
        artifact_id = self._file(db_session, project)
        source_id = self._document(db_session, project)
        conversation_id = self._conversation(db_session, admin_user, project)

        written = record_artifact_source_edges(
            db_session,
            project_id=project.id,
            conversation_id=conversation_id,
            user_id=admin_user.id,
            model_id="test-model",
            artifacts=[{"asset_kind": "file", "asset_id": str(artifact_id)}],
            source_refs=[_ref(source_id, chunk=2)],
            claim_citations=[],
        )
        db_session.flush()

        assert written == 1
        (edge,) = self._edges_for(db_session, artifact_id)
        assert edge.tenant_id is None
        assert edge.upstream_id == source_id
        assert edge.downstream_id == artifact_id

    def test_idempotent_on_rerun(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        self._ensure_project_tenant(db_session, project)
        artifact_id = self._file(db_session, project)
        refs = [_ref(self._document(db_session, project), chunk=1)]
        kwargs = dict(
            project_id=project.id,
            conversation_id=self._conversation(db_session, admin_user, project),
            user_id=admin_user.id,
            model_id=None,
            artifacts=[{"asset_kind": "file", "asset_id": str(artifact_id)}],
            source_refs=refs,
            claim_citations=[],
        )
        record_artifact_source_edges(db_session, **kwargs)
        record_artifact_source_edges(db_session, **kwargs)
        db_session.flush()
        assert len(self._edges_for(db_session, artifact_id)) == 1

    def test_skips_self_and_conversation_refs(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        self._ensure_project_tenant(db_session, project)
        artifact_id = self._file(db_session, project)
        written = record_artifact_source_edges(
            db_session,
            project_id=project.id,
            conversation_id=self._conversation(db_session, admin_user, project),
            user_id=admin_user.id,
            model_id=None,
            artifacts=[{"asset_kind": "file", "asset_id": str(artifact_id)}],
            source_refs=[
                {"kind": "file", "id": str(artifact_id), "locator": None},
                {"kind": "conversation", "id": str(uuid.uuid4()), "locator": None},
                {"kind": "not-a-kind", "id": str(uuid.uuid4()), "locator": None},
            ],
            claim_citations=[],
        )
        assert written == 0
        assert self._edges_for(db_session, artifact_id) == []

    def test_truncated_ledger_is_stamped(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        self._ensure_project_tenant(db_session, project)
        artifact_id = self._file(db_session, project)
        record_artifact_source_edges(
            db_session,
            project_id=project.id,
            conversation_id=self._conversation(db_session, admin_user, project),
            user_id=admin_user.id,
            model_id=None,
            artifacts=[{"asset_kind": "file", "asset_id": str(artifact_id)}],
            source_refs=[_ref(self._document(db_session, project), chunk=1)],
            claim_citations=[],
            refs_truncated=True,
        )
        db_session.flush()
        (edge,) = self._edges_for(db_session, artifact_id)
        assert edge.edge_metadata["provenance_truncated"] is True

    def test_invalid_source_locator_fails_closed(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        self._ensure_project_tenant(db_session, project)
        artifact_id = self._file(db_session, project)
        source_id = self._document(db_session, project)
        with pytest.raises(ValueError, match="invalid artifact source locator"):
            record_artifact_source_edges(
                db_session,
                project_id=project.id,
                conversation_id=self._conversation(db_session, admin_user, project),
                user_id=admin_user.id,
                model_id=None,
                artifacts=[{"asset_kind": "file", "asset_id": str(artifact_id)}],
                source_refs=[
                    {
                        "kind": "document",
                        "id": str(source_id),
                        "locator": {"line_range": [1, 3]},
                        "label": "Generated transform",
                    }
                ],
                claim_citations=[],
            )
        assert self._edges_for(db_session, artifact_id) == []
