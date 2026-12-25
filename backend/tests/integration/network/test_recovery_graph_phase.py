"""Source files, retained provenance and date repair run together under checkpoints."""

import uuid
from datetime import datetime, timezone

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from sqlalchemy import text
from sqlmodel import select

from backend.models.tables.files import DataTableFile
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.ontology.projection.materialization_dependencies import (
    relationship_dependency_fingerprint,
)
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.recovery_graph_verification import (
    recover_retained_graph,
    revalidate_graph_proof,
    revalidate_source_graph_proof,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source import (
    RecoveryReadLimit,
)
from backend.tests.integration.ontology.test_recovery_relationship_evidence import seed

pytestmark = pytest.mark.integration


def setup(session, project, monkeypatch, tmp_path):
    args, edge, evidence = seed(session, project, monkeypatch)
    mapping, table = args["mapping"], args["table"]
    rel = dict(
        args["resolved"][0].relationship, valid_from_column="played_at", valid_to_column="played_at"
    )
    args["resolved"][0].relationship.update(rel)
    mapping.mapping_config = {**mapping.mapping_config, "relationship_mappings": [rel]}
    session.add(mapping)
    session.commit()
    backend = LocalFilesystemBackend(tmp_path / "objects")
    monkeypatch.setattr(
        "backend.modules.object_storage.factory.get_object_storage", lambda: backend
    )
    rows = pa.table({"playerid": [1, 1], "played_at": ["2023-01-01", "2023-03-01"]})
    sink = pa.BufferOutputStream()
    pq.write_table(rows, sink)
    data = sink.getvalue().to_pybytes()
    key = "recovery/source.parquet"
    backend.put(key, data, content_type="application/octet-stream")
    session.add(
        DataTableFile(
            tenant_id=project.tenant_id,
            datatable_id=table.id,
            content="data",
            parquet_object_key=key,
            row_count=2,
            size_bytes=len(data),
            begin_transaction_id=table.live_transaction_id,
            file_order=0,
            row_id_start=0,
        )
    )
    edge.valid_from = edge.valid_to = datetime(2023, 2, 1, tzinfo=timezone.utc)
    session.add(edge)
    run = session.exec(
        select(TabularOntologyMaterializationRun).where(
            TabularOntologyMaterializationRun.mapping_id == mapping.id,
            TabularOntologyMaterializationRun.status == "queued",
        )
    ).one()
    plan = {
        **args["plan"],
        "mapping_fingerprint": mapping_content_fingerprint(mapping),
        "relationship_dependencies": relationship_dependency_fingerprint(session, mapping=mapping),
    }
    run.execution_options = {**run.execution_options, "bounded_recovery": plan}
    run.status, run.lease_token = "running", uuid.uuid4()
    session.add(run)
    session.commit()
    return (
        dict(
            run=run,
            mapping=mapping,
            table=table,
            resolved=args["resolved"],
            projection_envelope=args["projection_envelope"],
            validation=MappingValidation(
                entity_type="person",
                identity_columns=["playerid"],
                name_column=None,
                property_mappings=[],
                relationship_mappings=[rel],
                aggregation="time_series",
                time_series_properties=mapping.mapping_config["time_series_properties"],
            ),
            verified_entity_counts={"entities": 1, "claims": 0},
            check_cancel=lambda: None,
            phase_checkpoint=session.commit,
            progress_callback=lambda *_: None,
            limits=RecoveryReadLimit(),
            page_size=1,
        ),
        edge,
        evidence,
    )


def test_actual_graph_phase_repairs_only_source_proven_gap_and_retains_before_image(
    db_session, project, monkeypatch, tmp_path
):
    args, edge, evidence = setup(db_session, project, monkeypatch, tmp_path)
    evidence_query = text(
        "SELECT to_jsonb(e),ctid::text FROM ontology_relationship_contributions e WHERE id=:id"
    )
    before = db_session.execute(evidence_query, {"id": evidence.id}).one()
    assert recover_retained_graph(db_session, **args) == {
        "entities": 1,
        "relationships": 1,
        "unresolved": 0,
    }
    db_session.refresh(edge)
    assert edge.valid_from == datetime(2023, 1, 1, tzinfo=timezone.utc)
    assert edge.valid_to == datetime(2023, 3, 1, 23, 59, 59, 999999, tzinfo=timezone.utc)
    run = args["run"]
    plan = run.execution_options["bounded_recovery"]
    assert plan["graph_verification"]["complete"]
    assert plan["interval_repair"]["backups"][str(edge.id)]["before"]["valid_from"].startswith(
        "2023-02-01"
    )
    assert run.status == "running" and run.entity_count == run.row_count == 0
    assert db_session.execute(evidence_query, {"id": evidence.id}).one() == before
    q = text("SELECT to_jsonb(e),ctid::text FROM entity_relationships e WHERE id=:id")
    repaired = db_session.execute(q, {"id": edge.id}).one()
    revalidate_graph_proof(db_session, **final_args(args))
    recover_retained_graph(db_session, **args)
    revalidate_graph_proof(db_session, **final_args(args))
    assert db_session.execute(q, {"id": edge.id}).one() == repaired


@pytest.mark.parametrize("damage", ["budget", "extra_date", "provenance", "cancel"])
def test_graph_refuses_unproven_or_unbudgeted_change_before_output_writes(
    db_session, project, monkeypatch, tmp_path, damage
):
    args, edge, evidence = setup(db_session, project, monkeypatch, tmp_path)
    if damage == "budget":
        args["max_repairs"] = 0
    elif damage == "extra_date":
        edge.valid_from = datetime(2022, 1, 1, tzinfo=timezone.utc)
        db_session.add(edge)
    elif damage == "provenance":
        evidence.evidence_locator = {"wrong": True}
        db_session.add(evidence)
    else:

        def cancel():
            raise RuntimeError("cancelled")

        args["check_cancel"] = cancel
    db_session.commit()
    q = text("SELECT to_jsonb(e),ctid::text FROM entity_relationships e WHERE id=:id")
    before = db_session.execute(q, {"id": edge.id}).one()
    with pytest.raises((ValueError, RuntimeError)):
        recover_retained_graph(db_session, **args)
    db_session.rollback()
    assert db_session.execute(q, {"id": edge.id}).one() == before
    assert (
        not args["run"]
        .execution_options["bounded_recovery"]
        .get("graph_verification", {})
        .get("complete", False)
    )


def final_args(args):
    return {
        key: value
        for key, value in args.items()
        if key not in {"validation", "limits", "page_size", "max_repairs"}
    }


def test_graph_final_revision_fence_refuses_later_change(
    db_session, project, monkeypatch, tmp_path
):
    args, edge, _ = setup(db_session, project, monkeypatch, tmp_path)
    recover_retained_graph(db_session, **args)
    from sqlmodel import Session

    with Session(db_session.get_bind()) as other:
        other.execute(
            text(
                "UPDATE entity_relationships SET updated_at=updated_at+interval '1 second' "
                "WHERE id=:id"
            ),
            {"id": edge.id},
        )
        other.commit()
    with pytest.raises(ValueError, match="changed after its committed backup"):
        revalidate_graph_proof(db_session, **final_args(args))


def test_graph_retry_cannot_replace_saved_budget(db_session, project, monkeypatch, tmp_path):
    args, _, _ = setup(db_session, project, monkeypatch, tmp_path)
    recover_retained_graph(db_session, **args)
    args["max_repairs"] = 999
    with pytest.raises(ValueError, match="saved resource budget"):
        recover_retained_graph(db_session, **args)


def test_partial_repair_resume_rechecks_mixed_page_without_rewriting_committed_edge(
    db_session, project, monkeypatch, tmp_path
):
    from copy import copy, deepcopy
    from dataclasses import replace

    from backend.models.knowledge.entities import EntityRelationship
    from backend.models.knowledge.ontology_relationship_contributions import (
        OntologyRelationshipContribution,
    )
    from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunKey
    from backend.modules.ontology.relationship_contributions.tabular_assertions import (
        tabular_assertion_id,
    )
    from backend.modules.ontology.tabular_mapping.materialization import interval_recovery
    from backend.modules.ontology.tabular_mapping.materialization.relationship_match_window import (
        relationship_contribution_key,
    )

    args, edge, evidence = setup(db_session, project, monkeypatch, tmp_path)
    second = copy(args["resolved"][0])
    second.relationship = {**second.relationship, "relationship_type": "also_observed"}
    args["resolved"].append(second)
    mapping = args["mapping"]
    mapping.mapping_config = {
        **mapping.mapping_config,
        "relationship_mappings": [item.relationship for item in args["resolved"]],
    }
    db_session.refresh(edge)
    db_session.refresh(evidence)
    key = relationship_contribution_key(
        relationship=second.relationship,
        mapping_id=mapping.id,
        row_key=edge.properties["_tabular"]["row_key"],
        from_entity_id=edge.from_entity_id,
        to_entity_id=edge.to_entity_id,
    )
    properties = deepcopy(edge.properties)
    properties["_tabular"]["relationship_key"] = key
    other = EntityRelationship(
        **{
            **edge.model_dump(),
            "id": uuid.uuid4(),
            "relationship_type": "also_observed",
            "properties": properties,
        }
    )
    db_session.add(other)
    db_session.flush()
    db_session.add(
        OntologyRelationshipContribution(
            **{
                **evidence.model_dump(),
                "id": uuid.uuid4(),
                "relationship_type": "also_observed",
                "relationship_id": other.id,
                "contribution_key": key,
                "relationship_properties": properties,
            }
        )
    )
    run = args["run"]
    plan = deepcopy(run.execution_options["bounded_recovery"])
    plan["mapping_fingerprint"] = mapping_content_fingerprint(mapping)
    for kind, value in (
        ("relationship_id", str(other.id)),
        ("relationship_key", key),
        ("assertion_id", str(tabular_assertion_id(key))),
    ):
        db_session.add(
            TabularMaterializationRunKey(
                run_id=uuid.UUID(plan["checkpoint_run_id"]),
                generation=uuid.UUID(plan["scratch_generation"]),
                kind=kind,
                key=value,
                is_new=False,
            )
        )
    run.execution_options = {**run.execution_options, "bounded_recovery": plan}
    db_session.add_all([run, mapping])
    db_session.commit()
    args["validation"] = replace(
        args["validation"], relationship_mappings=mapping.mapping_config["relationship_mappings"]
    )
    args["page_size"] = 2
    monkeypatch.setattr(interval_recovery, "_BATCH", 1)

    def interrupted():
        db_session.commit()
        backups = (
            run.execution_options["bounded_recovery"].get("interval_repair", {}).get("backups", {})
        )
        if len(backups) == 1:
            raise RuntimeError("stopped after first repair commit")

    args["phase_checkpoint"] = interrupted
    with pytest.raises(RuntimeError, match="first repair commit"):
        recover_retained_graph(db_session, **args)
    backup = run.execution_options["bounded_recovery"]["interval_repair"]["backups"]
    repaired_id = next(iter(backup))
    q = text("SELECT to_jsonb(e),ctid::text FROM entity_relationships e WHERE id=CAST(:id AS uuid)")
    already_repaired = db_session.execute(q, {"id": repaired_id}).one()
    args["phase_checkpoint"] = db_session.commit
    assert recover_retained_graph(db_session, **args)["relationships"] == 2
    revalidate_graph_proof(db_session, **final_args(args))
    assert db_session.execute(q, {"id": repaired_id}).one() == already_repaired


@pytest.mark.parametrize(
    "damage", [None, "revision", "counts", "budget", "source", "ledger", "cancel"]
)
def test_completed_graph_resume_revalidates_source_and_outputs_without_repairs(
    db_session, project, monkeypatch, tmp_path, damage
):
    args, edge, _ = setup(db_session, project, monkeypatch, tmp_path)
    counts = recover_retained_graph(db_session, **args)
    query = text("SELECT to_jsonb(e),ctid::text FROM entity_relationships e WHERE id=:id")
    plan = args["run"].execution_options["bounded_recovery"]
    if damage == "revision":
        db_session.execute(
            text(
                "UPDATE entity_relationships SET updated_at=updated_at+interval '1 second' "
                "WHERE id=:id"
            ),
            {"id": edge.id},
        )
        db_session.commit()
    elif damage == "counts":
        from copy import deepcopy

        options = deepcopy(args["run"].execution_options)
        options["bounded_recovery"]["graph_verification"]["unresolved"] += 1
        args["run"].execution_options = options
    elif damage == "budget":
        from dataclasses import replace

        args["limits"] = replace(args["limits"], seconds=119)
    elif damage == "source":
        from backend.modules.object_storage.factory import get_object_storage

        sink = pa.BufferOutputStream()
        pq.write_table(
            pa.table({"playerid": [1, 1], "played_at": ["2022-01-01", "2023-03-01"]}), sink
        )
        get_object_storage().put("recovery/source.parquet", sink.getvalue().to_pybytes())
    elif damage == "ledger":
        from backend.models.tables.tabular_materialization_scratch import (
            TabularMaterializationRunKey,
        )

        db_session.add(
            TabularMaterializationRunKey(
                run_id=uuid.UUID(plan["checkpoint_run_id"]),
                generation=uuid.UUID(plan["scratch_generation"]),
                kind="unresolved_target",
                key="0" * 64,
            )
        )
        db_session.commit()
    elif damage == "cancel":

        def cancelled():
            raise RuntimeError("cancelled")

        args["check_cancel"] = cancelled
    before = db_session.execute(query, {"id": edge.id}).one()
    kwargs = {**final_args(args), "validation": args["validation"], "limits": args["limits"]}
    if damage:
        with pytest.raises((ValueError, RuntimeError)):
            revalidate_source_graph_proof(db_session, **kwargs)
        db_session.rollback()
    else:
        assert revalidate_source_graph_proof(db_session, **kwargs) == counts
        assert (
            args["run"].execution_options["bounded_recovery"]["graph_verification"]
            == plan["graph_verification"]
        )
    assert db_session.execute(query, {"id": edge.id}).one() == before
