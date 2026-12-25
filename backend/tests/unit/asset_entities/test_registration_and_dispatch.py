"""Registration, input validation, and dispatch tests for the entities asset."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.modules.asset_graph import get_asset
from backend.modules.asset_graph.assets import entities as entities_module
from backend.modules.asset_graph.assets.entities import (
    EntitiesCancelled,
    EntitiesError,
    materialize_entities,
)
from backend.modules.ontology.asset_contracts.types import CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS
from backend.tests.unit.asset_entities.helpers import (
    _add_contract_mode_policy,
    _set_document_contract_mode,
    make_context,
    make_doc,
    seed_chunks,
)

pytestmark = pytest.mark.unit


class TestRegistration:
    def test_asset_registered_with_correct_metadata(self) -> None:
        defn = get_asset("entities")
        assert defn.key == "entities"
        assert defn.group == "ingestion"
        assert "document.chunks" in defn.deps


class TestMissingInputs:
    def test_missing_partition_key_raises(
        self,
        db_session: Session,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        ctx = make_context(db_session, partition_key=None)
        with pytest.raises(EntitiesError):
            materialize_entities(context=ctx)

    def test_invalid_partition_key_raises(
        self,
        db_session: Session,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        ctx = make_context(db_session, partition_key="not-a-uuid")
        with pytest.raises(EntitiesError):
            materialize_entities(context=ctx)

    def test_missing_document_raises(
        self,
        db_session: Session,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        ctx = make_context(db_session, partition_key=str(uuid.uuid4()))
        with pytest.raises(EntitiesError):
            materialize_entities(context=ctx)


class TestNoChunksFastPath:
    def test_skips_resolver_when_no_chunks(
        self,
        db_session: Session,
        project: Project,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        doc = make_doc(db_session, project)
        ctx = make_context(db_session, partition_key=str(doc.id))

        result = materialize_entities(context=ctx)

        assert result["entities_created"] == 0
        assert result["entities_merged"] == 0
        assert fake_resolver.calls == []


class TestHappyPath:
    def test_dispatches_chunks_to_resolver(
        self,
        db_session: Session,
        project: Project,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        doc = make_doc(db_session, project)
        seeded = seed_chunks(db_session, doc, ["alpha content", "beta content"])
        fake_resolver.return_value = {
            "created": 3,
            "merged": 1,
            "relationships": 2,
            "failed_batches": [],
        }
        ctx = make_context(db_session, partition_key=str(doc.id))

        result = materialize_entities(context=ctx)

        assert result["entities_created"] == 3
        assert result["entities_merged"] == 1
        assert result["relationships_created"] == 2
        assert result["failed_batches"] == []
        assert len(fake_resolver.calls) == 1
        call = fake_resolver.calls[0]
        assert call["project_id"] == project.id
        chunks_arg = call["chunks"]
        assert [chunk["chunk_id"] for chunk in chunks_arg] == [seeded[0].id, seeded[1].id]
        assert [chunk["chunk_index"] for chunk in chunks_arg] == [0, 1]
        assert chunks_arg[0]["document_title"] == "ent-probe"
        assert chunks_arg[0]["document_id"] == str(doc.id)
        assert chunks_arg[0]["content"] == "alpha content"
        assert call["resume_key"] == f"{project.id}:document:{doc.id}"

    def test_records_document_scoped_projection_run(
        self,
        db_session: Session,
        project: Project,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        doc = make_doc(db_session, project)
        seed_chunks(db_session, doc, ["alpha content", "beta content"])
        fake_resolver.return_value = {
            "created": 3,
            "merged": 1,
            "relationships": 0,
            "failed_batches": [],
            "run_id": str(uuid.uuid4()),
        }

        result = materialize_entities(context=make_context(db_session, str(doc.id)))

        projection_run = db_session.get(
            OntologyProjectionRun,
            uuid.UUID(result["projection_run_id"]),
        )
        assert projection_run is not None
        assert projection_run.status == "completed"
        assert projection_run.source_asset_kind == "document"
        assert projection_run.source_asset_id == doc.id
        assert projection_run.projector_id == f"document_entity_projector:{doc.id}"
        assert projection_run.write_scope == f"document_entity_projector:document:{doc.id}"
        assert projection_run.metadata_json["resume_key"] == f"{project.id}:document:{doc.id}"
        assert projection_run.metadata_json["chunk_count"] == 2
        assert projection_run.metadata_json["ontology_contract_status"] == "ready"
        assert projection_run.metadata_json["ontology_contract"]["status"] == "ready"
        assert projection_run.stage_statuses["entity_projection"]["status"] == "completed"
        assert (
            projection_run.stage_statuses["entity_projection"]["details"]["chunks_processed"] == 2
        )
        assert projection_run.stage_statuses["graph_writes"]["details"]["entities_created"] == 3
        assert projection_run.stage_statuses["graph_writes"]["details"]["entities_merged"] == 1

    def test_resume_key_is_document_scoped_across_same_project(
        self,
        db_session: Session,
        project: Project,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        first_doc = make_doc(db_session, project, title="first")
        second_doc = make_doc(db_session, project, title="second")
        seed_chunks(db_session, first_doc, ["first content"])
        seed_chunks(db_session, second_doc, ["second content"])

        materialize_entities(context=make_context(db_session, str(first_doc.id)))
        materialize_entities(context=make_context(db_session, str(second_doc.id)))

        assert [call["resume_key"] for call in fake_resolver.calls] == [
            f"{project.id}:document:{first_doc.id}",
            f"{project.id}:document:{second_doc.id}",
        ]
        runs = db_session.scalars(
            select(OntologyProjectionRun)
            .where(col(OntologyProjectionRun.source_asset_kind) == "document")
            .where(
                col(OntologyProjectionRun.projector_id).in_(
                    [
                        f"document_entity_projector:{first_doc.id}",
                        f"document_entity_projector:{second_doc.id}",
                    ]
                )
            )
            .order_by(col(OntologyProjectionRun.source_asset_id))
        ).all()
        assert {run.metadata_json["resume_key"] for run in runs} == {
            f"{project.id}:document:{first_doc.id}",
            f"{project.id}:document:{second_doc.id}",
        }

    def test_cancelled_execution_stops_document_projection(
        self,
        db_session: Session,
        project: Project,
        fake_session_factory,
    ) -> None:
        doc = make_doc(db_session, project)
        seed_chunks(db_session, doc, ["alpha content"])
        execution = AssetGraphExecution(
            asset_key="entities",
            partition_key=str(doc.id),
            dedupe_key=f"legacy\x1fentities\x1f{doc.id}",
            status=AssetGraphExecutionStatus.RUNNING,
        )
        db_session.add(execution)
        db_session.commit()
        db_session.refresh(execution)

        async def _cancelled_resolver(
            *,
            project_id,
            chunks,
            session_factory,
            on_progress=None,
            allowed_entity_types=(),
            allowed_relationship_types=(),
            project_relationships=True,
            resume_key=None,
            should_cancel=None,
            max_chunk_tokens=None,
            projection_envelope=None,
            extraction_review_mode="off",
        ):
            execution.status = AssetGraphExecutionStatus.CANCELLED
            db_session.add(execution)
            db_session.commit()
            assert should_cancel is not None
            assert should_cancel()
            if on_progress is not None:
                on_progress(1, len(chunks), 0)
            return {"created": 1, "merged": 0, "relationships": 0, "failed_batches": []}

        entities_module._resolve_fn = _cancelled_resolver

        with pytest.raises(EntitiesCancelled):
            materialize_entities(
                context=make_context(
                    db_session,
                    str(doc.id),
                    metadata={"asset_graph_execution_id": str(execution.id)},
                )
            )

        projection_run = db_session.scalar(
            select(OntologyProjectionRun)
            .where(col(OntologyProjectionRun.source_asset_id) == doc.id)
            .order_by(col(OntologyProjectionRun.created_at).desc())
        )
        assert projection_run is not None
        assert projection_run.status == "failed"
        assert projection_run.stage_statuses["entity_projection"]["status"] == "failed"
        assert "cancelled" in projection_run.failure_summary

    def test_cancelled_execution_metadata_must_match_document_partition(
        self,
        db_session: Session,
        project: Project,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        doc = make_doc(db_session, project)
        seed_chunks(db_session, doc, ["alpha content"])
        unrelated_execution = AssetGraphExecution(
            asset_key="entities",
            partition_key=str(uuid.uuid4()),
            dedupe_key=f"legacy\x1fentities\x1f{uuid.uuid4()}",
            status=AssetGraphExecutionStatus.CANCELLED,
        )
        db_session.add(unrelated_execution)
        db_session.commit()
        db_session.refresh(unrelated_execution)

        result = materialize_entities(
            context=make_context(
                db_session,
                str(doc.id),
                metadata={"asset_graph_execution_id": str(unrelated_execution.id)},
            )
        )

        assert result["projection_run_id"] is not None
        assert len(fake_resolver.calls) == 1
        assert fake_resolver.calls[0]["should_cancel"] is not None
        assert fake_resolver.calls[0]["should_cancel"]() is False


class TestRelationshipProjectionGate:
    """The contract mode decides whether the single read's relationships project
    as edges. ``entities_only`` (the document default) must not silently start
    emitting relationship edges now that extraction produces them in one pass."""

    def test_run_settings_can_narrow_a_contract_but_cannot_enable_forbidden_relationships(
        self,
        db_session,
        project,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        doc = make_doc(db_session, project)
        seed_chunks(db_session, doc, ["alpha content"])
        _set_document_contract_mode(
            db_session, project, doc, CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS
        )
        materialize_entities(
            context=make_context(db_session, str(doc.id), metadata={"project_relationships": False})
        )
        assert fake_resolver.calls[-1]["project_relationships"] is False
        _set_document_contract_mode(db_session, project, doc, "entities_only")
        materialize_entities(
            context=make_context(db_session, str(doc.id), metadata={"project_relationships": True})
        )
        assert fake_resolver.calls[-1]["project_relationships"] is False

    def test_entities_only_contract_disables_relationship_projection(
        self,
        db_session: Session,
        project: Project,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        doc = make_doc(db_session, project)
        seed_chunks(db_session, doc, ["alpha content"])
        _set_document_contract_mode(db_session, project, doc, "entities_only")

        materialize_entities(context=make_context(db_session, str(doc.id)))

        assert fake_resolver.calls[0]["project_relationships"] is False

    def test_entities_and_relationships_contract_enables_projection(
        self,
        db_session: Session,
        project: Project,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        doc = make_doc(db_session, project)
        seed_chunks(db_session, doc, ["alpha content"])
        _set_document_contract_mode(
            db_session, project, doc, CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS
        )

        materialize_entities(context=make_context(db_session, str(doc.id)))

        assert fake_resolver.calls[0]["project_relationships"] is True

    def test_null_tenant_document_resolves_config_via_project_tenant(
        self,
        db_session: Session,
        project: Project,
        fake_resolver,
        fake_session_factory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Legacy documents predate tenancy (tenant_id NULL) while projection
        policies and resolution contracts are tenanted. Config resolution must
        use the PROJECT's tenant: compiling with the document's NULL tenant
        made both row families invisible, silently degrading every legacy
        document to entities_only and skipping resolution dispatch entirely.
        The sibling tests mask this by hand-aligning doc.tenant_id; this one
        keeps the document production-shaped."""
        import backend.modules.ontology.identity_resolution.fixpoint as fp
        from backend.modules.ontology.identity_resolution.fixpoint import FixpointResult

        doc = make_doc(db_session, project)
        seed_chunks(db_session, doc, ["alpha content"])
        assert doc.tenant_id is None  # guard: stays NULL, unlike the sibling tests
        _add_contract_mode_policy(db_session, project, CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS)
        db_session.add(
            EntityResolutionContract(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="person",
            )
        )
        db_session.commit()

        fake_resolver.return_value = {
            "created": 1,
            "merged": 0,
            "relationships": 0,
            "failed_batches": [],
            "run_id": str(uuid.uuid4()),
            "entity_types_touched": ["person"],
        }
        captured: list[dict] = []

        def fake_fixpoint(session, **kwargs):
            captured.append(kwargs)
            return FixpointResult(converged=True, complete=True)

        monkeypatch.setattr(fp, "resolve_to_fixpoint", fake_fixpoint)

        materialize_entities(context=make_context(db_session, str(doc.id)))

        # The tenanted policy was found: relationships project.
        assert fake_resolver.calls[0]["project_relationships"] is True
        # The tenanted resolution contract was found AND resolution runs under
        # the project tenant (entities are written with it).
        assert [c["entity_type_name"] for c in captured] == ["person"]
        assert captured[0]["tenant_id"] == project.tenant_id
