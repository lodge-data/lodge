"""Hardening tests for the entities asset."""

from __future__ import annotations

import pytest
from sqlmodel import Session, col, select

from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets import entities as entities_module
from backend.modules.asset_graph.assets.entities import EntitiesError, materialize_entities
from backend.tests.unit.asset_entities.helpers import make_context, make_doc, seed_chunks

pytestmark = pytest.mark.unit


class TestHardening:
    def test_title_crlf_stripped_before_dispatch(
        self,
        db_session: Session,
        project: Project,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        title_with_newline = "Real Title\nFAKE LOG ENTRY level=ERROR"
        doc = make_doc(db_session, project, title=title_with_newline)
        seed_chunks(db_session, doc, ["chunk content"])
        ctx = make_context(db_session, partition_key=str(doc.id))

        materialize_entities(context=ctx)

        dispatched_title = fake_resolver.calls[0]["chunks"][0]["document_title"]
        assert "\n" not in dispatched_title
        assert "\r" not in dispatched_title
        assert "Real Title" in dispatched_title
        assert "FAKE LOG ENTRY" in dispatched_title

    def test_ssrf_guard_rejects_private_base_url(self) -> None:
        from backend.modules.asset_graph.assets.entities import _validate_llm_base_url

        with pytest.raises(EntitiesError):
            _validate_llm_base_url("http://169.254.169.254/latest/meta-data/")
        with pytest.raises(EntitiesError):
            _validate_llm_base_url("http://10.0.0.5:8080/v1")
        with pytest.raises(EntitiesError):
            _validate_llm_base_url("http://172.16.5.10:8080/v1")
        with pytest.raises(EntitiesError):
            _validate_llm_base_url("file:///etc/passwd")
        with pytest.raises(EntitiesError):
            _validate_llm_base_url("http://api.openai.com\r\nHost: evil/v1")

        _validate_llm_base_url(None)
        _validate_llm_base_url("")
        _validate_llm_base_url("https://api.openai.com/v1")
        _validate_llm_base_url("https://api.anthropic.com/v1")

    def test_resolver_exception_propagates_as_run_failure(
        self,
        db_session: Session,
        project: Project,
        fake_session_factory,
    ) -> None:
        async def _exploding(**kwargs):
            raise RuntimeError("simulated LLM outage")

        entities_module._resolve_fn = _exploding
        try:
            doc = make_doc(db_session, project)
            seed_chunks(db_session, doc, ["chunk content"])
            ctx = make_context(db_session, partition_key=str(doc.id))

            with pytest.raises(RuntimeError):
                materialize_entities(context=ctx)

            projection_run = db_session.scalars(
                select(OntologyProjectionRun)
                .where(col(OntologyProjectionRun.source_asset_id) == doc.id)
                .order_by(col(OntologyProjectionRun.started_at).desc())
            ).first()
            assert projection_run is not None
            assert projection_run.status == "failed"
            assert projection_run.stage_statuses["entity_projection"]["status"] == "failed"
            assert projection_run.stage_statuses["graph_writes"]["status"] == "skipped"
        finally:
            entities_module._resolve_fn = None
