"""Resolution dispatch respects admitted document type scopes."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets.entities import EntitiesError, materialize_entities
from backend.modules.ontology.asset_contracts.types import CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS
from backend.tests.unit.asset_entities.helpers import (
    _add_contract_mode_policy,
    _set_document_contract_mode,
    make_context,
    make_doc,
    seed_chunks,
)


def bounded_person_contract(session, project):
    for policy in session.exec(
        select(OntologyProjectionPolicy).where(OntologyProjectionPolicy.project_id == project.id)
    ).all():
        policy.metadata_json = {
            "ontology_contract_mode": "entities_only",
            "entity_type_scope": "selected",
            "allowed_entity_types": ["person"],
        }
        session.add(policy)
    for contract in session.exec(
        select(EntityResolutionContract).where(
            EntityResolutionContract.project_id == project.id,
            EntityResolutionContract.entity_type_name == "*",
        )
    ).all():
        session.delete(contract)
    session.commit()


class TestResolutionDispatch:
    """After extraction, the asset dispatches the learned fixpoint engine per
    touched entity type that has a configured entity_resolution contract, and
    surfaces the 3-band summary + provenance on the projection run."""

    def test_dispatches_resolution_and_surfaces_summary(
        self,
        db_session: Session,
        project: Project,
        fake_resolver,
        fake_session_factory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import backend.modules.ontology.identity_resolution.fixpoint as fp
        from backend.modules.ontology.identity_resolution.fixpoint import (
            FixpointResult,
            ResolutionPass,
        )

        doc = make_doc(db_session, project)
        seed_chunks(db_session, doc, ["alpha content"])
        _set_document_contract_mode(db_session, project, doc, "entities_only")
        bounded_person_contract(db_session, project)
        # The admitted person scope has no contract for an unexpected comet result.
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
            "entity_types_touched": ["comet", "person"],
        }

        canned = FixpointResult(
            converged=True,
            complete=True,
            total_auto_merges=2,
            total_review=1,
            total_cannot_link=0,
        )
        canned.passes.append(
            ResolutionPass(
                pass_number=1,
                auto_merges=2,
                candidate_pairs_truncated=False,
                saturated_entities=0,
                revision_id=uuid.uuid4(),
                review=1,
                cannot_link=0,
                run_id=uuid.uuid4(),
            )
        )
        captured: list[dict] = []

        def fake_fixpoint(session, **kwargs):
            captured.append(kwargs)
            return canned

        monkeypatch.setattr(fp, "resolve_to_fixpoint", fake_fixpoint)

        result = materialize_entities(context=make_context(db_session, str(doc.id)))

        # Only the type WITH a contract is resolved; comet is skipped.
        assert [c["entity_type_name"] for c in captured] == ["person"]

        run = db_session.get(OntologyProjectionRun, uuid.UUID(result["projection_run_id"]))
        stage = run.stage_statuses["entity_resolution"]
        assert stage["status"] == "completed"
        details = stage["details"]
        assert details["skipped_no_contract"] == ["comet"]
        assert details["by_entity_type"]["person"]["auto_merge"] == 2
        assert details["by_entity_type"]["person"]["review"] == 1
        assert details["by_entity_type"]["person"]["complete"] is True
        assert len(details["resolver_run_ids"]) == 1
        assert len(details["graph_revision_ids"]) == 1

    def test_missing_resolution_contract_blocks_before_extraction(
        self,
        db_session: Session,
        project: Project,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        doc = make_doc(db_session, project)
        seed_chunks(db_session, doc, ["alpha content"])
        _set_document_contract_mode(db_session, project, doc, "entities_only")
        fake_resolver.return_value = {
            "created": 1,
            "merged": 0,
            "relationships": 0,
            "failed_batches": [],
            "run_id": str(uuid.uuid4()),
            "entity_types_touched": ["person"],
        }

        bounded_person_contract(db_session, project)
        with pytest.raises(EntitiesError, match="No entity resolution contract"):
            materialize_entities(context=make_context(db_session, str(doc.id)))
        assert fake_resolver.calls == []
        run = db_session.exec(
            select(OntologyProjectionRun).where(OntologyProjectionRun.source_asset_id == doc.id)
        ).one()
        assert run.status == "blocked"


def test_wildcard_resolution_contract_dispatches_for_all_touched_types(
    db_session: Session,
    project: Project,
    fake_resolver,
    fake_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Open-vocab document extraction is governed by the WILDCARD ('*')
    resolution contract; touched types are source-defined. The dispatch must
    fall back to the wildcard entry (regression: an exact-name-only lookup
    silently skipped resolution for every real type)."""
    import backend.modules.ontology.identity_resolution.fixpoint as fp
    from backend.modules.ontology.identity_resolution.fixpoint import FixpointResult

    doc = make_doc(db_session, project)
    seed_chunks(db_session, doc, ["alpha content"])
    _add_contract_mode_policy(db_session, project, CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS)
    db_session.commit()

    fake_resolver.return_value = {
        "created": 2,
        "merged": 0,
        "relationships": 0,
        "failed_batches": [],
        "run_id": str(uuid.uuid4()),
        "entity_types_touched": ["person", "organization"],
    }
    captured: list[dict] = []

    def fake_fixpoint(session, **kwargs):
        captured.append(kwargs)
        return FixpointResult(converged=True, complete=True)

    monkeypatch.setattr(fp, "resolve_to_fixpoint", fake_fixpoint)

    materialize_entities(context=make_context(db_session, str(doc.id)))

    assert sorted(c["entity_type_name"] for c in captured) == [
        "organization",
        "person",
    ]
