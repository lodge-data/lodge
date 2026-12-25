"""A document the branch extracted is extracted on Main after the merge.

On top of the season branch (``scenario.py``), the branch extracts documents
(a succeeded ``entities`` execution, written by the dispatcher's status
writer) and Main's extraction console then asks which documents still need
extraction (``resolve_batch_scope``: ``never_run`` and ``stale``):

- ``created``: created and extracted on the branch;
- ``edited``: a Main document the branch edited (copy-on-write) and extracted;
  Main never ran it;
- ``retried``: the same, but Main's own run of it was dead-lettered;
- ``failed``: created on the branch, its extraction dead-lettered;
- ``unread``: created on the branch, never extracted;
- ``uncommitted``: created and extracted on the branch after the commit, so
  the merge does not promote it.

Main must not queue the first three again; the rest still need extraction.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id, project_branch_scope
from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.documents.documents import Document
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.modules.asset_graph.dispatch.status import upsert_execution_status
from backend.modules.ontology.extraction_batch.scope import resolve_batch_scope
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.tests.acceptance.branches import scenario as fixture_scenario
from backend.tests.integration.branches.branch_merge_helpers import commit_everything

SUCCEEDED = AssetGraphExecutionStatus.SUCCEEDED
DEAD_LETTER = AssetGraphExecutionStatus.DEAD_LETTER


def _authorize_extraction(session: Session, scenario: fixture_scenario.Scenario) -> None:
    branch_id = current_project_branch_id()
    session.add(
        OntologyProjectionPolicy(
            tenant_id=scenario.project.tenant_id,
            project_id=scenario.project.id,
            project_branch_id=branch_id,
            source_asset_kind="document",
            target_asset_key="entities",
            metadata_json={
                "ontology_contract_mode": "entities_only",
                "entity_type_scope": "unbounded",
            },
        )
    )
    session.add(
        EntityResolutionContract(
            tenant_id=scenario.project.tenant_id,
            project_id=scenario.project.id,
            project_branch_id=branch_id,
            entity_type_name="*",
            strategy="deterministic_only",
        )
    )
    session.flush()


def _document(scenario: fixture_scenario.Scenario, title: str) -> Document:
    return Document(
        tenant_id=scenario.project.tenant_id,
        project_id=scenario.project.id,
        title=title,
        source_path=f"scouting/{title}.txt",
        processing_status="complete",
        kind="text",
        chunk_count=1,
    )


def _extract(
    session: Session, scenario: fixture_scenario.Scenario, document_id: uuid.UUID, status: str
) -> None:
    upsert_execution_status(
        session,
        asset_key="entities",
        partition_key=str(document_id),
        source="extraction_batch",
        status=status,
        now=datetime.now(timezone.utc),
        tenant_id=scenario.project.tenant_id,
    )


def _main_documents(session: Session, scenario: fixture_scenario.Scenario) -> dict[str, Any]:
    _authorize_extraction(session, scenario)
    edited, retried = _document(scenario, "edited"), _document(scenario, "retried")
    session.add_all([edited, retried])
    session.commit()
    _extract(session, scenario, retried.id, DEAD_LETTER)
    session.commit()
    main_run = session.exec(
        select(AssetGraphExecution).where(col(AssetGraphExecution.partition_key) == str(retried.id))
    ).one()
    return {"edited": edited, "retried": retried, "retried_run": main_run.id}


def _branch_work(
    session: Session, scenario: fixture_scenario.Scenario, main: dict[str, Any]
) -> dict[str, uuid.UUID]:
    """Branch-side document ids by name (the working copy's for an edit)."""

    ids: dict[str, uuid.UUID] = {}
    with project_branch_scope(scenario.branch.id):
        _authorize_extraction(session, scenario)
        for name in ("created", "failed", "unread"):
            document = _document(scenario, name)
            session.add(document)
            session.flush()
            ids[name] = document.id
        for name in ("edited", "retried"):
            working = ensure_working_copy(
                session, main[name], resource_kind="document", display_name=name
            )
            working.title = f"{name} on the branch"
            session.add(working)
            session.flush()
            ids[name] = working.id
        session.commit()
        for name in ("created", "edited", "retried"):
            _extract(session, scenario, ids[name], SUCCEEDED)
        _extract(session, scenario, ids["failed"], DEAD_LETTER)
        session.commit()
    commit_everything(session, scenario.branch)
    with project_branch_scope(scenario.branch.id):
        uncommitted = _document(scenario, "uncommitted")
        session.add(uncommitted)
        session.commit()
        _extract(session, scenario, uncommitted.id, SUCCEEDED)
        session.commit()
        ids["uncommitted"] = uncommitted.id
    return ids


def _needs_extraction(
    session: Session, scenario: fixture_scenario.Scenario, names: dict[uuid.UUID, str], scope: str
) -> list[str]:
    session.expire_all()
    found = resolve_batch_scope(
        session,
        project_id=scenario.project.id,
        tenant_id=scenario.project.tenant_id,
        scope_kind=scope,
    )
    return sorted(names[document_id] for document_id in found if document_id in names)


def test_a_document_the_branch_extracted_is_not_extracted_again_on_main(
    admin_client: Any,
    db_session: Session,
    branch_built: fixture_scenario.Scenario,
    subtests: Any,
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent", lambda session: True
    )
    scenario = branch_built
    main = _main_documents(db_session, scenario)
    ids = _branch_work(db_session, scenario, main)
    branch_names = {document_id: name for name, document_id in ids.items()}
    with project_branch_scope(scenario.branch.id):
        branch_never_run = _needs_extraction(db_session, scenario, branch_names, "never_run")
        branch_stale = _needs_extraction(db_session, scenario, branch_names, "stale")
    with subtests.test(msg="the branch extracted three documents"):
        assert branch_never_run == ["failed", "unread"]
        assert branch_stale == []

    fixture_scenario.merge(admin_client, db_session, scenario)
    main_names = {
        **{ids[name]: name for name in ("created", "failed", "unread", "uncommitted")},
        main["edited"].id: "edited",
        main["retried"].id: "retried",
    }
    with subtests.test(msg="Main does not extract them again"):
        assert _needs_extraction(db_session, scenario, main_names, "never_run") == [
            "failed",
            "unread",
        ]
    with subtests.test(msg="the extractions are current on Main"):
        stale = _needs_extraction(db_session, scenario, main_names, "stale")
        assert stale == branch_stale
    with subtests.test(msg="Main's own run of a document keeps its id"):
        retried = db_session.get(AssetGraphExecution, main["retried_run"])
        assert retried is not None
        assert (retried.status, retried.project_branch_id) == (SUCCEEDED, None)
        assert retried.partition_key == str(main["retried"].id)
    with subtests.test(msg="what the merge did not promote stays with the branch"):
        left = db_session.exec(
            select(AssetGraphExecution.partition_key)
            .where(col(AssetGraphExecution.project_branch_id) == scenario.branch.id)
            .execution_options(include_all_project_branches=True)
        ).all()
        assert sorted(left) == sorted(
            str(ids[name]) for name in ("failed", "retried", "uncommitted")
        )
