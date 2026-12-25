"""Deployment semantics fence unchanged admission and incremental reuse."""

import pytest

from backend.models.base import utcnow
from backend.modules.ontology.projection.async_runs import (
    claim_materialization_run,
    enqueue_materialization_run,
)
from backend.modules.ontology.projection.materialization_baseline import (
    certified_incremental_baseline,
)
from backend.modules.ontology.projection.materialization_dependencies import (
    relationship_dependency_fingerprint,
)
from backend.modules.ontology.projection.materialization_semantics import (
    RELATIONSHIP_IDENTITY_CONTRACT as CURRENT,
)
from backend.modules.ontology.projection.materialization_semantics import (
    RELATIONSHIP_IDENTITY_OPTION as KEY,
)
from backend.modules.ontology.tabular_mapping.materialization.entity_reuse import (
    certified_entity_baseline,
)
from backend.modules.ontology.tabular_mapping.materialization.initialization import (
    initialize_materialization_run,
)
from backend.tests.unit.tabular.test_materialization_baseline import _history
from backend.tests.unit.tabular.test_tabular_materialization_async_runs import _table_and_mapping


def _add_relationship(session, project, mapping):
    table, target = _table_and_mapping(session, project)
    target_run = enqueue_materialization_run(
        session, mapping=target, datatable=table, tenant_id=project.tenant_id, actor_id=None
    )
    target_run.status = "completed"
    target_run.completed_at = utcnow()
    mapping.mapping_config = {
        **mapping.mapping_config,
        "relationship_mappings": [
            {
                "relationship_type": "references",
                "source_columns": ["team_identity_key"],
                "target_identity_columns": ["team_identity_key"],
                "target_mapping_id": str(target.id),
            }
        ],
    }
    session.add(mapping)
    session.commit()


@pytest.mark.parametrize("stamp", [None, "old", CURRENT])
def test_unchanged_enqueue_requires_current_relationship_semantics(db_session, project, stamp):
    table, mapping = _table_and_mapping(db_session, project)
    _add_relationship(db_session, project, mapping)
    run = enqueue_materialization_run(
        db_session, mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None
    )
    assert run.execution_options[KEY] == CURRENT
    options = dict(run.execution_options)
    options.pop(KEY)
    if stamp is not None:
        options[KEY] = stamp
    run.execution_options = options
    run.status = "completed"
    run.completed_at = utcnow()
    db_session.add(run)
    db_session.commit()
    next_run = enqueue_materialization_run(
        db_session, mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None
    )
    assert (next_run.id == run.id) == (stamp == CURRENT)
    assert next_run.execution_options[KEY] == CURRENT


@pytest.mark.parametrize(
    "prior_stamp,current_stamp",
    [(None, None), ("old", "old"), (None, CURRENT), ("old", CURRENT), (CURRENT, CURRENT)],
)
def test_incremental_certificate_rejects_missing_or_old_relationship_semantics(
    db_session, project, prior_stamp, current_stamp
):
    table, mapping, prior, current = _history(db_session, project)
    _add_relationship(db_session, project, mapping)
    dependencies = relationship_dependency_fingerprint(db_session, mapping=mapping)
    for run, stamp in [(prior, prior_stamp), (current, current_stamp)]:
        run.execution_options = {
            **run.execution_options,
            "relationship_dependency_fingerprint": dependencies,
            **({KEY: stamp} if stamp is not None else {}),
        }
        db_session.add(run)
    db_session.commit()
    result = certified_incremental_baseline(
        db_session, run=current, mapping=mapping, datatable=table
    )
    assert (result is not None) == (prior_stamp == current_stamp == CURRENT)


@pytest.mark.parametrize("entry", ["claim", "initialize"])
def test_execution_replaces_untrusted_old_contract_stamp(db_session, project, entry):
    table, mapping = _table_and_mapping(db_session, project)
    _add_relationship(db_session, project, mapping)
    run = enqueue_materialization_run(
        db_session, mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None
    )
    run.execution_options = {**run.execution_options, KEY: "caller-supplied", "retained": True}
    db_session.add(run)
    db_session.commit()
    if entry == "claim":
        claimed = claim_materialization_run(db_session, run_id=run.id)
        assert type(claimed).__name__ == "Claimed"
    else:
        initialize_materialization_run(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
            existing_run=run,
        )
    assert run.execution_options[KEY] == CURRENT
    assert run.execution_options["retained"] is True


def test_synchronous_new_run_stamps_server_semantics(db_session, project):
    table, mapping = _table_and_mapping(db_session, project)
    _add_relationship(db_session, project, mapping)
    run = initialize_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        existing_run=None,
    )
    assert run.execution_options[KEY] == CURRENT


def test_relationship_upgrade_reuses_entities_but_not_relationship_baseline(db_session, project):
    table, mapping, prior, current = _history(db_session, project)
    _add_relationship(db_session, project, mapping)
    current.source_transaction_id = prior.source_transaction_id
    table.live_transaction_id = prior.source_transaction_id
    prior.execution_options = {KEY: "old"}
    current.execution_options = {KEY: CURRENT}
    db_session.add_all([table, prior, current])
    db_session.commit()
    assert (
        certified_entity_baseline(db_session, run=current, mapping=mapping, datatable=table).id
        == prior.id
    )
    assert (
        certified_incremental_baseline(db_session, run=current, mapping=mapping, datatable=table)
        is None
    )
