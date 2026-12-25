"""Cross-run checkpoint adoption executes against committed PostgreSQL ledgers."""

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_materialization_scratch import (
    TabularMaterializationRunRelationshipObservation,
)
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularMaterializationRunCursor,
    TabularOntologyMapping,
)
from backend.modules.ontology.tabular_mapping.materialization.entity_checkpoint_retry import (
    copy_failed_entity_checkpoint,
)
from backend.modules.ontology.tabular_mapping.materialization.resume import ResumeCursorContext
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.tests.integration.tabular.test_tabular_prepared_retry import (
    _prepared_attempt,
)
from backend.tests.integration.tabular.test_tabular_prepared_retry import (
    committed_project as committed_project,
)
from backend.tests.integration.tabular.test_tabular_prepared_retry import (
    db_session as db_session,
)
from backend.tests.integration.tabular.test_tabular_prepared_retry import (
    project as project,
)

pytestmark = pytest.mark.integration


def _merged_branch(session, project) -> uuid.UUID:
    from backend.tests.integration.branches.branch_merge_helpers import new_branch

    return new_branch(session, project).id


@pytest.mark.parametrize(
    "mismatch",
    [
        None,
        "partial",
        "fingerprint",
        "missing_output",
        "interrupted",
        "force_rebuild",
        # A merge moved a failed branch run to Main (merge_mapping_runs); its
        # observations still carry the branch's label and bundle namespace.
        "moved_from_branch",
    ],
)
def test_successor_adopts_only_complete_intact_entity_prefix(
    db_session, project, mismatch, monkeypatch
):
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.materialization.entity_checkpoint_retry._PAGE", 2
    )
    prior, current, _, _ = _prepared_attempt(db_session, project, 3)
    if mismatch == "force_rebuild":
        current.execution_options = {"force_rebuild": True}
        db_session.add(current)
    table = db_session.get(DataTable, current.datatable_id)
    mapping = db_session.get(TabularOntologyMapping, current.mapping_id)
    table.live_transaction_id = current.source_transaction_id
    db_session.add(table)
    scratch = RunScratch(db_session, run_id=prior.id)
    contribution_ids = []
    for ordinal in range(3):
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
            canonical_name=f"Person {ordinal}",
        )
        db_session.add(entity)
        db_session.flush()
        contribution = EntityTabularContribution(
            project_id=project.id,
            tenant_id=project.tenant_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=prior.id,
            entity_id=entity.id,
            row_key=str(ordinal),
            identity_values={"identity": str(ordinal)},
        )
        db_session.add(contribution)
        db_session.flush()
        contribution_ids.append(contribution.id)
        scratch.write_entities(
            [
                {
                    "ordinal": ordinal,
                    "row_key": str(ordinal),
                    "entity_id": entity.id,
                    "contribution_id": contribution.id,
                    "is_new": True,
                    "compiled_existing": False,
                    "changed": True,
                    "property_purged": False,
                }
            ]
        )
        scratch.write_keys("entity_key", {str(ordinal): False})
    now = utcnow()
    evidence_ids = [uuid.uuid4() for _ in range(3)]
    branch_label = _merged_branch(db_session, project) if mismatch == "moved_from_branch" else None
    for ordinal, evidence_id in enumerate(evidence_ids):
        db_session.add(
            TabularMaterializationRunRelationshipObservation(
                run_id=prior.id,
                generation=scratch.generation,
                mapping_id=mapping.id,
                row_key=str(ordinal),
                relationship_id=uuid.uuid4(),
                branch_scope_id=uuid.uuid4(),
                bundle_id=uuid.uuid4(),
                created_at=now,
                updated_at=now,
                project_id=project.id,
                tenant_id=project.tenant_id,
                source_entity_id=entity.id,
                target_entity_id=entity.id,
                evidence_id=evidence_id,
                mapping_ordinal=0,
                projection_run_id=uuid.uuid4(),
                relationship_projection_run_id=uuid.uuid4(),
            )
        )
    if branch_label is not None:
        db_session.flush()
        db_session.execute(
            text(
                "UPDATE tabular_materialization_run_relationship_observations "
                "SET project_branch_id = :branch WHERE run_id = :run"
            ),
            {"branch": branch_label, "run": prior.id},
        )
    context = ResumeCursorContext("fingerprint", "head")
    db_session.add(
        TabularMaterializationRunCursor(
            run_id=prior.id,
            scratch_generation=scratch.generation,
            rows_committed=2 if mismatch == "partial" else 3,
            stream_fingerprint="other" if mismatch == "fingerprint" else "fingerprint",
            head_row_keys_checksum="head",
            failure_count=0,
        )
    )
    if mismatch == "missing_output":
        db_session.delete(db_session.get(EntityTabularContribution, contribution_ids[0]))
    db_session.commit()
    destination = RunScratch(db_session, run_id=current.id)
    arguments = dict(
        run=current,
        mapping=mapping,
        datatable=table,
        validation=SimpleNamespace(aggregation="latest_per_identity"),
        rows=RowSource.from_list([{"identity": str(i)} for i in range(3)]),
        context=context,
        projection_envelope=SimpleNamespace(run_id=None),
        scratch=destination,
    )
    if mismatch == "interrupted":

        def stop_after_committed_page():
            db_session.commit()
            raise RuntimeError("interrupted after a committed page")

        with pytest.raises(RuntimeError, match="interrupted after a committed page"):
            copy_failed_entity_checkpoint(
                db_session, **arguments, phase_checkpoint=stop_after_committed_page
            )
        assert db_session.get(TabularMaterializationRunCursor, current.id) is None
        assert destination.count_entities() == 2
        partial_generation = destination.generation
    adopted = copy_failed_entity_checkpoint(
        db_session, **arguments, phase_checkpoint=db_session.commit
    )
    assert adopted is (mismatch in (None, "interrupted"))
    if mismatch == "interrupted":
        assert destination.generation != partial_generation
    cursor = db_session.get(TabularMaterializationRunCursor, current.id)
    if adopted:
        assert cursor.rows_committed == 3
        assert destination.count_entities() == 3
        assert destination.count_keys("entity_key") == 3
        contributions = list(
            db_session.scalars(
                select(EntityTabularContribution).where(
                    EntityTabularContribution.id.in_(contribution_ids)
                )
            )
        )
        assert len(contributions) == 3
        assert {c.materialization_run_id for c in contributions} == {prior.id}
        observations = list(
            db_session.scalars(
                select(TabularMaterializationRunRelationshipObservation).where(
                    TabularMaterializationRunRelationshipObservation.run_id == current.id
                )
            )
        )
        assert {o.evidence_id for o in observations} == set(evidence_ids)
        for copied in observations:
            original = db_session.get(
                TabularMaterializationRunRelationshipObservation,
                (
                    prior.id,
                    scratch.generation,
                    copied.mapping_id,
                    copied.row_key,
                    copied.relationship_id,
                    copied.target_entity_id,
                    copied.evidence_id,
                    copied.mapping_ordinal,
                ),
            )
            assert original is not None
            assert copied.projection_run_id == original.projection_run_id
            assert copied.relationship_projection_run_id == original.relationship_projection_run_id
    else:
        assert cursor is None
        assert destination.count_entities() == 0
