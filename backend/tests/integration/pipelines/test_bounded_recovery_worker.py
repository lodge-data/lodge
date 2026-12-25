"""The real worker adopts verified retained outputs without a materialization replay."""
# ruff: noqa: F811

from copy import deepcopy

import pytest
from sqlalchemy import text
from sqlmodel import select

from backend.core.runtime import Claimed, claim_run, fail_run
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology.projection.async_runs import RUN_KIND, enqueue_materialization_run
from backend.modules.ontology.projection.materialization_run_cancellation import (
    MaterializationRefreshPaused,
)
from backend.modules.ontology.tabular_mapping.bounded_recovery_plan import (
    enqueue_bounded_recovery,
    resume_bounded_recovery,
)
from backend.modules.ontology.tabular_mapping.property_index_runs import PROPERTY_INDEX_RUN_KIND
from backend.tests.integration.ontology.test_certified_identity_delta import _row, native_case  # noqa: F401
from backend.tests.integration.tabular.test_tabular_materialization_relationship_row_mode import (
    _seed_relationship_type,
)
from backend.tests.unit.tabular.test_tabular_property_index_runs import _Lease
from backend.workers.tabular_materialization import execute_materialization_run
from backend.workers.tabular_property_index import execute_property_index_run

pytestmark = pytest.mark.integration


def outputs(session, mapping_id):
    result = {}
    for table, column in (
        ("entity_tabular_contributions", "mapping_id"),
        ("entity_timeseries_source_refs", "mapping_id"),
        ("entity_timeseries_cache", "mapping_id"),
        ("entity_timeseries_source_cache", "mapping_id"),
        ("entities", "source_mapping_id"),
    ):
        result[table] = session.execute(
            text(
                f"SELECT to_jsonb(r),ctid::text FROM {table} r "
                f"WHERE {column}=:id ORDER BY to_jsonb(r)::text"
            ),
            {"id": mapping_id},
        ).all()
    return result


@pytest.mark.parametrize(
    "resume,damage",
    [
        (False, None),
        (True, None),
        ("reclaimed", None),
        ("reclaimed", "changed_after_verification"),
        ("reclaimed", "incomplete_history"),
    ],
)
@pytest.mark.parametrize("native_case", ["time_series"], indirect=True)
def test_actual_recovery_worker_preserves_outputs_and_certifies_bounded_index(
    db_session,
    session_factory,
    project,
    monkeypatch,
    native_case,
    resume,
    damage,
):
    commit, materialize, mapping, table = native_case
    _seed_relationship_type(
        db_session,
        project,
        name="observed_with",
        from_entity_type="account",
        to_entity_type="account",
    )
    mapping.mapping_config = {
        **mapping.mapping_config,
        "row_filter": None,
        "relationship_mappings": [
            {
                "relationship_type": "observed_with",
                "unresolved_target_policy": "skip",
                "source_columns": ["account_id"],
                "target_identity_columns": ["account_id"],
                "target_datatable_id": str(table.id),
                "target_mapping_id": str(mapping.id),
                "target_entity_type": "account",
                "valid_from_column": "observed_at",
                "valid_to_column": "observed_at",
            }
        ],
    }
    db_session.add(mapping)
    db_session.commit()
    commit("snapshot", [_row("one", "A"), _row("two", "A")])
    publication = materialize(force=True)

    def interrupt_completion(*args, **kwargs):
        raise RuntimeError("interrupted after graph commit")

    with monkeypatch.context() as interrupted:
        interrupted.setattr(
            "backend.modules.ontology.tabular_mapping.materialization.finalization.complete_tabular_materialization",
            interrupt_completion,
        )
        with pytest.raises(RuntimeError, match="interrupted after graph commit"):
            materialize(force=True, checkpoint=db_session.commit)
    db_session.rollback()
    checkpoint = db_session.exec(
        select(TabularOntologyMaterializationRun).where(
            TabularOntologyMaterializationRun.mapping_id == mapping.id,
            TabularOntologyMaterializationRun.status == "running",
        )
    ).one()
    # Model interruption after committed output phases. The predecessor's error
    # and terminal status must stay intact when the successor succeeds.
    checkpoint.status = "failed"
    checkpoint.error = "interrupted after graph commit"
    prior = TabularOntologyMapping(
        tenant_id=mapping.tenant_id,
        project_id=mapping.project_id,
        datatable_id=table.id,
        version=99,
        status="draft",
        name="Retained value definitions",
        schema_fingerprint=mapping.schema_fingerprint,
        mapping_config=deepcopy(mapping.mapping_config),
    )
    db_session.add_all([checkpoint, prior])
    db_session.commit()
    run = enqueue_bounded_recovery(
        db_session,
        mapping=mapping,
        table=table,
        checkpoint_id=checkpoint.id,
        publication_id=publication.id,
        previous_definition_mapping_id=prior.id,
        max_entities=1,
        max_index_changes=100,
    )
    db_session.commit()
    before = outputs(db_session, mapping.id)

    def forbidden(*args, **kwargs):
        raise AssertionError(
            "Recovery must never replay materialization or rebuild timeline values"
        )

    monkeypatch.setattr(
        "backend.modules.ontology.projection.runner.materialize_tabular_ontology_mapping", forbidden
    )
    monkeypatch.setattr(
        "backend.modules.ontology.timeseries.cache_normalized.mapped_source", forbidden
    )
    monkeypatch.setattr("backend.workers.runtime.get_session", session_factory)
    monkeypatch.setattr("backend.core.runtime.sessions.progress_session", session_factory)
    monkeypatch.setattr("backend.workers.tabular_property_index.progress_session", session_factory)
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain", lambda *a, **k: None
    )
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.property_index_runs.dispatch_property_index_run",
        lambda *a, **k: None,
    )
    # Even a compatible older typed index must not turn recovery into an empty
    # delta selection: recovery has no newly materialized scratch entities.
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.property_index_coverage.has_compatible_baseline",
        lambda *a, **k: True,
    )
    claim = claim_run(db_session, RUN_KIND, run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    if resume:

        def interrupt_cache(*args, **kwargs):
            raise RuntimeError("interrupted recovery after graph verification")

        with monkeypatch.context() as interrupted:
            interrupted.setattr(
                "backend.modules.ontology.tabular_mapping.bounded_recovery_worker.publish_cache_reuse",
                interrupt_cache,
            )
            with pytest.raises(RuntimeError, match="interrupted recovery"):
                execute_materialization_run(
                    run_id=run.id, lease=_Lease(), lease_token=claim.lease_token
                )
        db_session.expire_all()
        fail_run(
            db_session,
            RUN_KIND,
            run.id,
            lease_token=claim.lease_token,
            error="interrupted recovery after graph verification",
        )
        db_session.commit()
        interrupted_run = run
        saved = deepcopy(run.execution_options["bounded_recovery"])
        assert saved["entity_verification"]["complete"]
        assert saved["graph_verification"]["complete"]
        if resume == "reclaimed":
            for scratch in (
                "tabular_materialization_prepared_rows",
                "tabular_materialization_run_entities",
                "tabular_materialization_run_keys",
            ):
                db_session.execute(
                    text(f"DELETE FROM {scratch} WHERE run_id=:run"),
                    {"run": checkpoint.id},
                )
            db_session.execute(
                text(
                    "UPDATE tabular_materialization_preparation_cursors "
                    "SET preparation_complete=false,stream_fingerprint='' WHERE run_id=:run"
                ),
                {"run": checkpoint.id},
            )
            db_session.execute(
                text(
                    "UPDATE tabular_materialization_run_cursors "
                    "SET stream_fingerprint='' WHERE run_id=:run"
                ),
                {"run": checkpoint.id},
            )
            db_session.commit()
        if damage == "incomplete_history":
            damaged = deepcopy(saved)
            damaged["entity_verification"]["complete"] = False
            run.execution_options = {**run.execution_options, "bounded_recovery": damaged}
            db_session.add(run)
            db_session.commit()
            with pytest.raises(ValueError, match="complete original bounded proofs"):
                resume_bounded_recovery(
                    db_session,
                    mapping=mapping,
                    table=table,
                    prior_run_id=run.id,
                    reconstruct_verified=True,
                )
            db_session.rollback()
            assert run.status == "failed"
            assert outputs(db_session, mapping.id) == before
            return
        run = resume_bounded_recovery(
            db_session,
            mapping=mapping,
            table=table,
            prior_run_id=run.id,
            reconstruct_verified=resume == "reclaimed",
        )
        db_session.commit()
        assert run.id != interrupted_run.id
        assert run.execution_options["bounded_recovery"] == {
            **saved,
            **({"kind": "authenticated_source"} if resume == "reclaimed" else {}),
            "resume_parent_run_id": str(interrupted_run.id),
        }
        claim = claim_run(db_session, RUN_KIND, run.id)
        assert isinstance(claim, Claimed)
        db_session.commit()
        assert interrupted_run.status == "failed"
        monkeypatch.setattr(
            "backend.modules.ontology.tabular_mapping.bounded_recovery_worker.recover_retained_graph",
            forbidden,
        )
    if damage == "changed_after_verification":
        from backend.modules.ontology.tabular_mapping import bounded_recovery_worker as worker

        original = worker.record_cache_completion

        def change_after_verification(session, **kwargs):
            original(session, **kwargs)
            session.execute(
                text(
                    "UPDATE entities SET context_summary='concurrent change' "
                    "WHERE source_mapping_id=:mapping"
                ),
                {"mapping": mapping.id},
            )

        monkeypatch.setattr(worker, "record_cache_completion", change_after_verification)
        with pytest.raises(ValueError, match="witnesses changed before completion"):
            execute_materialization_run(
                run_id=run.id, lease=_Lease(), lease_token=claim.lease_token
            )
        db_session.expire_all()
        assert run.status != "completed"
        assert (
            run.execution_options["bounded_recovery"]["authenticated_source_verification"][
                "complete"
            ]
            is False
        )
        assert not db_session.exec(
            select(TabularOntologyPropertyIndexRun).where(
                TabularOntologyPropertyIndexRun.materialization_run_id == run.id
            )
        ).all()
        return
    execute_materialization_run(run_id=run.id, lease=_Lease(), lease_token=claim.lease_token)
    db_session.expire_all()
    assert run.status == "completed"
    if resume == "reclaimed":
        evidence = run.execution_options["bounded_recovery"]["authenticated_source_verification"]
        assert evidence["complete"] and evidence["source"]["complete"]
        assert evidence["entity_pages"] == evidence["relationship_pages"] == 1
    assert run.entity_count == 1 and run.row_count == 1 and run.relationship_count == 1
    assert checkpoint.status == "failed" and checkpoint.error == "interrupted after graph commit"
    assert outputs(db_session, mapping.id) == before
    child = db_session.exec(
        select(TabularOntologyPropertyIndexRun).where(
            TabularOntologyPropertyIndexRun.materialization_run_id == run.id,
        )
    ).one()
    assert child.status == "queued_v2"
    assert run.execution_options["property_index_work"]["selection"] == "full"
    assert child.rows_total == 1
    with pytest.raises(MaterializationRefreshPaused):
        enqueue_materialization_run(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
            trigger_kind="scheduled",
            force_rebuild=True,
        )
    db_session.rollback()
    index_claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, child.id)
    assert isinstance(index_claim, Claimed)
    db_session.commit()
    execute_property_index_run(run_id=child.id, lease=_Lease(), lease_token=index_claim.lease_token)
    db_session.expire_all()
    assert child.status == "completed"
    assert run.execution_options["property_index_coverage"]["entity_count"] == 1
    assert outputs(db_session, mapping.id) == before
