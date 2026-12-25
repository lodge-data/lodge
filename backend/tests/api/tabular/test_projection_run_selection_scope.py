"""Latest-run selection cannot choose another branch before scoped hydration."""

import uuid
from datetime import datetime, timedelta

from backend.api.admin_ontology.completeness.queries import _latest_projection_runs
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.project_branches import ProjectBranch


def test_latest_source_run_is_selected_inside_each_branch_with_full_metadata(db_session, project):
    source_id = uuid.uuid4()
    branches = [
        ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name=name)
        for name in ("selected", "other")
    ]
    db_session.add_all(branches)
    db_session.flush()
    branch_ids = [branch.id for branch in branches]
    project_id, tenant_id = project.id, project.tenant_id
    expected = {}
    complete_metadata = {"complete_evidence": "evidence " * 20000}
    for index, scope in enumerate([None, *branch_ids]):
        with project_branch_scope(scope):
            run = OntologyProjectionRun(
                tenant_id=tenant_id,
                project_id=project_id,
                source_asset_kind="document",
                source_asset_id=source_id,
                trigger_kind="manual",
                projector_id="document_entity_projector",
                write_scope=f"document:{source_id}",
                status="completed",
                started_at=datetime(2026, 1, 1) + timedelta(minutes=index),
                metadata_json=complete_metadata,
            )
            db_session.add(run)
            db_session.flush()
            expected[scope] = run.id
    db_session.commit()
    for scope in [None, *branch_ids]:
        with project_branch_scope(scope):
            latest = _latest_projection_runs(
                db_session,
                project_id=project_id,
                tenant_id=tenant_id,
                asset_refs=[("document", source_id)],
            )
            selected = latest[("document", source_id)]
            assert selected.id == expected[scope]
            assert selected.metadata_json == complete_metadata
