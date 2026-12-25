"""Source recovery admission preserves history and original repair budgets."""

import pytest
from sqlalchemy import func
from sqlmodel import select

from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesSourceCache
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun as Run
from backend.modules.ontology.tabular_mapping.timeline_recovery_plan import (
    enqueue_timeline_recovery,
    resume_timeline_recovery,
)
from backend.tests.integration.tabular.test_timeseries_cache_reuse_publication import seeded_publication

pytestmark = pytest.mark.integration


def setup(session, project, monkeypatch):
    data, source = seeded_publication(session, project, monkeypatch)
    prior = data["run"]
    prior.status, prior.lease_token, prior.error = "cancelled", None, "prior attempt stopped"
    session.add(prior)
    session.delete(session.get(EntityTimeSeriesSourceCache, (source.id, "played_at")))
    session.commit()
    return (
        dict(
            mapping=data["mapping"],
            table=data["table"],
            max_entities=1,
            max_matrices=1,
            max_cells=3,
            max_index_changes=5,
        ),
        prior,
        source,
    )


def test_admission_needs_no_retained_checkpoint_and_resume_preserves_budget(
    db_session, project, monkeypatch
):
    args, prior, source = setup(db_session, project, monkeypatch)
    run = enqueue_timeline_recovery(db_session, **args)
    db_session.commit()
    plan = run.execution_options["bounded_recovery"]
    assert plan["version"] == 2 and plan["kind"] == "source_timeline"
    assert plan["repair"] == {"source_ids": [str(source.id)], "max_matrices": 1, "max_cells": 3}
    assert "checkpoint_run_id" not in plan and "prepared_rows" not in plan
    assert run.status == "queued" and run.row_count == run.entity_count == 0
    assert not run.execution_options.get("force_rebuild")
    assert prior.status == "cancelled" and prior.error == "prior attempt stopped"
    run.status, run.lease_token = "cancelled", None
    run.execution_options = {
        **run.execution_options,
        "timeline_repair_progress": {
            "source_ids": [str(source.id)],
            "cells": 3,
        },
    }
    db_session.add(run)
    db_session.commit()
    successor = resume_timeline_recovery(
        db_session, mapping=args["mapping"], table=args["table"], prior_run_id=run.id
    )
    assert successor.id != run.id
    assert successor.execution_options["bounded_recovery"]["repair"] == plan["repair"]
    assert (
        successor.execution_options["timeline_repair_progress"]
        == run.execution_options["timeline_repair_progress"]
    )
    assert (
        successor.execution_options["bounded_recovery"]["index_generation"]
        != plan["index_generation"]
    )


@pytest.mark.parametrize(
    "damage", ["budget", "active", "source", "definitions", "relationship", "prior_recovery"]
)
def test_invalid_admission_never_queues(db_session, project, monkeypatch, damage):
    args, prior, source = setup(db_session, project, monkeypatch)
    if damage == "budget":
        args["max_matrices"] = 0
    elif damage == "active":
        prior.status = "running"
        db_session.add(prior)
    elif damage == "source":
        args["table"].live_transaction_id = None
        db_session.add(args["table"])
    elif damage == "definitions":
        source.definition_fingerprint = "changed"
        db_session.add(source)
    elif damage == "relationship":
        args["mapping"].mapping_config = {
            **args["mapping"].mapping_config,
            "relationship_mappings": [{}],
        }
        db_session.add(args["mapping"])
    elif damage == "prior_recovery":
        prior.execution_options = {**prior.execution_options, "bounded_recovery": {"version": 2}}
        db_session.add(prior)
    db_session.commit()
    before = db_session.exec(select(func.count()).select_from(Run)).one()
    with pytest.raises(ValueError):
        enqueue_timeline_recovery(db_session, **args)
    assert db_session.exec(select(func.count()).select_from(Run)).one() == before


@pytest.mark.parametrize(
    "damage", ["cells", "negative", "duplicate", "foreign", "source", "wrong_run"]
)
def test_resume_cannot_reset_or_expand_repair_accounting(db_session, project, monkeypatch, damage):
    from uuid import uuid4

    args, _, source = setup(db_session, project, monkeypatch)
    run = enqueue_timeline_recovery(db_session, **args)
    run.status, run.lease_token = "cancelled", None
    progress = {"source_ids": [str(source.id)], "cells": 3}
    if damage == "cells":
        progress["cells"] = 4
    elif damage == "negative":
        progress["cells"] = -1
    elif damage == "duplicate":
        progress["source_ids"].append(str(source.id))
    elif damage == "foreign":
        progress["source_ids"] = [str(uuid4())]
    elif damage == "source":
        args["table"].live_transaction_id = None
        db_session.add(args["table"])
    run.execution_options = {**run.execution_options, "timeline_repair_progress": progress}
    db_session.add(run)
    db_session.commit()
    before = db_session.exec(select(func.count()).select_from(Run)).one()
    with pytest.raises(ValueError):
        resume_timeline_recovery(
            db_session,
            mapping=args["mapping"],
            table=args["table"],
            prior_run_id=uuid4() if damage == "wrong_run" else run.id,
        )
    assert db_session.exec(select(func.count()).select_from(Run)).one() == before
