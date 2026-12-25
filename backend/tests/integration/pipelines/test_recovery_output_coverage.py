"""Current owned outputs must be a bijective match to verified retained output."""

import uuid
from copy import deepcopy

import pytest
from sqlmodel import select

from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_coverage import (
    verify_current_output_coverage,
)
from backend.tests.integration.ontology.test_recovery_claim_values import seed_claim
from backend.tests.integration.ontology.test_recovery_relationship_evidence import seed

pytestmark = pytest.mark.integration


def coverage_args(args, expected):
    return {key: args[key] for key in ("mapping", "table", "plan", "check_cancel")} | {
        "expected_counts": expected,
        "progress_callback": lambda *_: None,
        "page_size": 1,
    }


def test_current_coverage_matches_verified_counts_without_writes(db_session, project, monkeypatch):
    args, _, _ = seed(db_session, project, monkeypatch)
    expected = {"entities": 1, "relationships": 1, "claims": 0}
    assert verify_current_output_coverage(db_session, **coverage_args(args, expected)) == expected
    assert not db_session.dirty


@pytest.mark.parametrize("kind", ["entities", "relationships"])
def test_later_output_outside_checkpoint_is_refused(db_session, project, monkeypatch, kind):
    args, _, evidence = seed(db_session, project, monkeypatch)
    if kind == "entities":
        row = db_session.exec(
            select(EntityTabularContribution).where(
                EntityTabularContribution.mapping_id == args["mapping"].id
            )
        ).one()
        db_session.refresh(row)
        db_session.add(EntityTabularContribution(**{**row.model_dump(), "id": uuid.uuid4()}))
    else:
        db_session.refresh(evidence)
        db_session.add(
            OntologyRelationshipContribution(
                **{
                    **evidence.model_dump(),
                    "id": uuid.uuid4(),
                    "contribution_key": "later-output",
                }
            )
        )
    db_session.commit()
    with pytest.raises(
        ValueError, match="outside retained checkpoint|exceeds verified retained coverage"
    ):
        verify_current_output_coverage(
            db_session,
            **coverage_args(
                args,
                {
                    "entities": 2 if kind == "entities" else 1,
                    "relationships": 2 if kind == "relationships" else 1,
                    "claims": 0,
                },
            ),
        )


def test_claim_reverse_coverage_checks_live_ledger_membership(db_session, project, monkeypatch):
    args, claim, key, _ = seed_claim(db_session, project, monkeypatch)
    args["plan"] |= {
        "mapping_fingerprint": mapping_content_fingerprint(args["mapping"]),
        "source_transaction_id": str(args["table"].live_transaction_id),
        "schema_fingerprint": args["mapping"].schema_fingerprint,
    }
    expected = {"entities": 1, "relationships": 0, "claims": 1}
    assert verify_current_output_coverage(db_session, **coverage_args(args, expected)) == expected
    db_session.delete(key)
    db_session.commit()
    with pytest.raises(
        ValueError, match="outside retained checkpoint|exceeds verified retained coverage"
    ):
        verify_current_output_coverage(db_session, **coverage_args(args, expected))


@pytest.mark.parametrize("expected", [0, 2])
def test_counts_cannot_hide_missing_or_duplicate_coverage(
    db_session, project, monkeypatch, expected
):
    args, _, _ = seed(db_session, project, monkeypatch)
    with pytest.raises(ValueError, match="coverage"):
        verify_current_output_coverage(
            db_session,
            **coverage_args(
                args,
                {
                    "entities": expected,
                    "relationships": 1,
                    "claims": 0,
                },
            ),
        )


def test_change_during_final_progress_callback_invalidates_coverage(
    db_session, project, monkeypatch
):
    args, _, _ = seed(db_session, project, monkeypatch)

    def change_source(stage, *_):
        if stage == "recovery.coverage.claims":
            args["table"].live_transaction_id = None
            db_session.add(args["table"])
            db_session.commit()

    call = coverage_args(args, {"entities": 1, "relationships": 1, "claims": 0})
    call["progress_callback"] = change_source
    with pytest.raises(ValueError, match="inputs changed"):
        verify_current_output_coverage(db_session, **call)


def test_coverage_cancellation_does_not_modify_evidence(db_session, project, monkeypatch):
    args, _, evidence = seed(db_session, project, monkeypatch)
    db_session.refresh(evidence)
    before = deepcopy(evidence.model_dump())

    def cancel():
        raise RuntimeError("cancel requested")

    call = coverage_args(args, {"entities": 1, "relationships": 1, "claims": 0})
    call["check_cancel"] = cancel
    with pytest.raises(RuntimeError, match="cancel requested"):
        verify_current_output_coverage(db_session, **call)
    assert evidence.model_dump() == before


def test_claim_stream_merges_main_and_member_labels_in_id_order(db_session, project, monkeypatch):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
    from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunKey
    from backend.tests.support.main_membership import create_branch, join_main

    args, claim, key, _ = seed_claim(db_session, project, monkeypatch)
    args["plan"] |= {
        "mapping_fingerprint": mapping_content_fingerprint(args["mapping"]),
        "source_transaction_id": str(args["table"].live_transaction_id),
        "schema_fingerprint": args["mapping"].schema_fingerprint,
    }
    branch = create_branch(db_session, project, "Retained claims")
    db_session.refresh(claim)
    db_session.refresh(key)
    # Coverage checks membership, independently of the preceding value proof.
    # A nil ID also proves the first cursor does not silently skip that UUID.
    member = EntityIdentifierClaim(
        **{
            **claim.model_dump(),
            "id": uuid.UUID(int=0),
            "project_branch_id": branch.id,
        }
    )
    with selected_branch_scope(branch.id):
        db_session.add(member)
        db_session.flush()
    join_main(db_session, project, branch)
    db_session.add(
        TabularMaterializationRunKey(
            run_id=key.run_id,
            generation=key.generation,
            kind=key.kind,
            key=str(member.id),
            is_new=False,
        )
    )
    db_session.commit()
    expected = {"entities": 1, "relationships": 0, "claims": 2}
    assert verify_current_output_coverage(db_session, **coverage_args(args, expected)) == expected


def test_wrong_claim_type_cannot_hide_behind_index_prefix(db_session, project, monkeypatch):
    args, claim, _, _ = seed_claim(db_session, project, monkeypatch)
    args["plan"] |= {
        "mapping_fingerprint": mapping_content_fingerprint(args["mapping"]),
        "source_transaction_id": str(args["table"].live_transaction_id),
        "schema_fingerprint": args["mapping"].schema_fingerprint,
    }
    claim.entity_type_name = "organization"
    db_session.add(claim)
    db_session.commit()
    with pytest.raises(ValueError, match="outside retained checkpoint"):
        verify_current_output_coverage(
            db_session,
            **coverage_args(
                args,
                {
                    "entities": 1,
                    "relationships": 0,
                    "claims": 1,
                },
            ),
        )


def test_unbound_active_relationship_evidence_is_refused(db_session, project, monkeypatch):
    args, _, evidence = seed(db_session, project, monkeypatch)
    db_session.refresh(evidence)
    db_session.add(
        OntologyRelationshipContribution(
            **{
                **evidence.model_dump(),
                "id": uuid.uuid4(),
                "contribution_key": "unbound",
                "relationship_id": None,
            }
        )
    )
    db_session.commit()
    with pytest.raises(ValueError, match="outside retained checkpoint"):
        verify_current_output_coverage(
            db_session,
            **coverage_args(
                args,
                {
                    "entities": 1,
                    "relationships": 1,
                    "claims": 0,
                },
            ),
        )


@pytest.mark.parametrize("extra", [None, "entity", "relationship"])
def test_independent_source_coverage_survives_reclaimed_scratch(
    db_session, project, monkeypatch, extra
):
    import sqlite3
    from contextlib import closing
    from types import SimpleNamespace

    from sqlalchemy import text

    from backend.modules.ontology.tabular_mapping.materialization.recovery_source_proof import (
        SourceOutputProof,
    )

    args, edge, evidence = seed(db_session, project, monkeypatch)
    contribution = db_session.exec(
        select(EntityTabularContribution).where(
            EntityTabularContribution.mapping_id == args["mapping"].id
        )
    ).one()
    row = dict(
        row_key=contribution.row_key,
        entity_id=contribution.entity_id,
        contribution_id=contribution.id,
        source_id=uuid.uuid4(),
    )
    if extra == "entity":
        db_session.refresh(contribution)
        db_session.add(
            EntityTabularContribution(**{**contribution.model_dump(), "id": uuid.uuid4()})
        )
    elif extra == "relationship":
        db_session.refresh(evidence)
        db_session.add(
            OntologyRelationshipContribution(
                **{**evidence.model_dump(), "id": uuid.uuid4(), "contribution_key": "extra-current"}
            )
        )
    for name in ("tabular_materialization_run_entities", "tabular_materialization_run_keys"):
        db_session.execute(
            text(f"DELETE FROM {name} WHERE run_id=:run"),
            {"run": args["plan"]["checkpoint_run_id"]},
        )
    db_session.commit()
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE sources(key BLOB PRIMARY KEY)")
        db.execute("INSERT INTO sources VALUES (?)", (bytes.fromhex(row["row_key"]),))
        proof = SourceOutputProof(SimpleNamespace(db=db), lambda: None)
        proof.record_entity_page([row], [], "a" * 64)
        proof.record_relationship_page(
            [
                dict(
                    id=str(edge.id),
                    source=dict(
                        row_key=row["row_key"],
                        entity_id=row["entity_id"],
                        id=row["contribution_id"],
                    ),
                )
            ],
            "b" * 64,
        )
        expected = dict(entities=1, relationships=1, claims=0)
        call = {**coverage_args(args, expected), "source_proof": proof}
        if extra:
            with pytest.raises(ValueError, match="coverage|checkpoint"):
                verify_current_output_coverage(db_session, **call)
        else:
            assert verify_current_output_coverage(db_session, **call) == expected
        assert not db_session.dirty
