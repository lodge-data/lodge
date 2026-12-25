"""A mapping's input approval admits its later syncs until the mapping changes.

Every scheduled sync of a table creates a new materialization. An approval
pinned to the one revision reviewed when it was granted stopped admitting any
later run, so an import that changed a grant input was refused. These tests pin
that a leased run of an approved, unchanged mapping is admitted with its own
revision, by the Python admission and by the database guard alike, and that
changing the mapping's configuration ends the approval.
"""

from __future__ import annotations

import json
import uuid
from contextlib import nullcontext
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.assets.materializations import AssetMaterialization
from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.permissions.data_access.input_approvals import (
    current_approvals,
    listed_approvals,
)
from backend.modules.permissions.data_access.rule_store import get_rule
from backend.modules.permissions.data_access.source_input_authority import (
    source_input_admission,
)
from backend.tests.integration.access.test_access_change_inputs import (
    COACH_RULE,
    _approvals,
    _roster_mapping,
    _rule_id,
)
from backend.tests.integration.access.test_access_change_sets import (
    _decide,
    _draft,
    _operations,
    _preview,
)
from backend.tests.integration.access.test_access_change_sets import (
    world as world,
)
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def _next_sync(
    owner_engine, f: AccessFixture, mapping_id: uuid.UUID, branch_id: uuid.UUID | None = None
) -> tuple[uuid.UUID, uuid.UUID]:
    """A sync of the mapping's table on ``branch_id``: a branch revision and a leased run."""
    scope = project_branch_scope(branch_id) if branch_id else nullcontext()
    with scope, Session(owner_engine) as session:
        # Raw SQL: the ORM hides a branch's rows from a session on Main.
        mapping = session.execute(
            text(
                "SELECT id,datatable_id,schema_fingerprint FROM tabular_ontology_mappings "
                "WHERE id=:m"
            ),
            {"m": mapping_id},
        ).one()
        # One active run per mapping and branch: earlier test syncs have finished.
        session.execute(
            text(
                "UPDATE tabular_ontology_materialization_runs SET status='succeeded',"
                "completed_at=now() WHERE mapping_id=:m "
                "AND status IN ('queued','running','stalled')"
            ),
            {"m": mapping_id},
        )
        transaction = DataTableTransaction(
            datatable_id=mapping.datatable_id,
            tenant_id=f.tenant,
            transaction_type="snapshot",
            parquet_object_key="test/roster-branch.parquet",
            idempotency_key=uuid.uuid4().hex,
            committed_at=utcnow(),
            committed_by=uuid.UUID(f.principal.principal_id),
        )
        session.add(transaction)
        session.flush()
        materialization = AssetMaterialization(
            project_id=f.project,
            tenant_id=f.tenant,
            project_branch_id=branch_id,
            asset_kind="datatable",
            asset_id=mapping.datatable_id,
            metadata_json={"transaction_id": str(transaction.id)},
        )
        run = TabularOntologyMaterializationRun(
            project_id=f.project,
            tenant_id=f.tenant,
            project_branch_id=branch_id,
            datatable_id=mapping.datatable_id,
            mapping_id=mapping.id,
            source_transaction_id=transaction.id,
            schema_fingerprint=mapping.schema_fingerprint,
            status="running",
            lease_token=uuid.uuid4(),
            lease_expires_at=utcnow() + timedelta(minutes=10),
        )
        session.add_all([materialization, run])
        session.commit()
        return materialization.id, run.id


def _approve_coach(engine, owner_engine, f, ids) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    mapping_id, reviewed = _roster_mapping(owner_engine, f)
    change_id, _ = _draft(engine, f, _operations(f, ids, uuid.uuid4()))
    _preview(owner_engine, f, change_id)
    _decide(engine, owner_engine, f, change_id, "approve")
    rule_id = _rule_id(owner_engine, f, COACH_RULE)
    [approval] = [a for a in _approvals(owner_engine, rule_id) if a["source_kind"] == "mapping"]
    assert approval["materialization_id"] == reviewed
    return mapping_id, rule_id, approval["id"]


def _admitted(
    owner_engine, f, mapping_id, rule_id, materialization_id, run_id, *, row_fields=None
) -> dict:
    """What the Python admission and the database guard each say about one row of the run.

    ``row_fields`` adds columns to the written row, such as its branch label.
    """
    with Session(owner_engine) as session:
        # Raw SQL: the ORM hides a branch's run from a session on Main.
        lease_token = session.scalar(
            text("SELECT lease_token FROM tabular_ontology_materialization_runs WHERE id=:r"),
            {"r": run_id},
        )
        admission = source_input_admission(
            session,
            f.project,
            None,
            run_id=run_id,
            lease_token=lease_token,
            mapping_id=mapping_id,
            materialization_id=materialization_id,
        )
        current = current_approvals(session, get_rule(session, f.project, rule_id))
        session.rollback()
    # The worker writes as the approver, so the guard sees the receipt it registered.
    actor = admission.actor_id if admission is not None else uuid.UUID(f.principal.principal_id)
    row = uuid.uuid4()
    with (
        tenant_scope(f.tenant),
        principal_scope(AccessPrincipal("user", str(actor))),
        Session(owner_engine) as session,
    ):
        if admission is not None:
            admission.authorize(session, f.project, "relationship", [row])
        guard = session.scalar(
            text(
                "SELECT lodge_private.grant_input_source_approval("
                ":p, :r, 'relationship', "
                "CAST(:fields AS jsonb) || jsonb_build_object('id', CAST(:row AS text)))"
            ),
            {"p": f.project, "r": rule_id, "row": row, "fields": json.dumps(row_fields or {})},
        )
        session.rollback()
    return {
        "admission": admission.approvals if admission is not None else (),
        "guard": guard,
        "current": current,
    }


def test_a_later_sync_of_an_unchanged_approved_mapping_is_admitted(owner_engine, world):
    f, ids, engine = world
    mapping_id, rule_id, approval_id = _approve_coach(engine, owner_engine, f, ids)

    materialization_id, run_id = _next_sync(owner_engine, f, mapping_id)
    result = _admitted(owner_engine, f, mapping_id, rule_id, materialization_id, run_id)

    assert result["admission"] == (approval_id,)
    assert result["guard"] == approval_id
    assert approval_id in result["current"]


def test_changing_the_mapping_configuration_ends_its_approval(owner_engine, world):
    f, ids, engine = world
    mapping_id, rule_id, approval_id = _approve_coach(engine, owner_engine, f, ids)
    with Session(owner_engine) as session:
        mapping = session.get(TabularOntologyMapping, mapping_id)
        mapping.mapping_config = {
            **mapping.mapping_config,
            "relationship_mappings": [
                {"relationship_type": "manages", "source_column": "assistant_id"}
            ],
        }
        session.add(mapping)
        session.commit()

    materialization_id, run_id = _next_sync(owner_engine, f, mapping_id)
    result = _admitted(owner_engine, f, mapping_id, rule_id, materialization_id, run_id)

    assert result["admission"] == ()
    assert result["guard"] is None
    assert approval_id not in result["current"]


def test_output_policy_keeps_the_original_mapping_approval(owner_engine, world):
    f, ids, engine = world
    mapping_id, rule_id, approval_id = _approve_coach(engine, owner_engine, f, ids)
    with Session(owner_engine) as session:
        mapping = session.get(TabularOntologyMapping, mapping_id)
        mapping.source_writeback = {"conflict": "refuse", "unwritable": "refuse"}
        mapping.updated_at = utcnow() + timedelta(seconds=5)
        session.commit()
        listed = listed_approvals(session, f.project, rule_id)
        assert not next(a for a in listed if a["id"] == approval_id)["sheet_changed"]
        # Before write-back shipped the immutable evidence lacked the new key.
        assert session.scalar(
            text(
                "SELECT public.lodge_mapping_input((a.source_snapshot->'mapping')"
                "-'source_writeback')"
                "=public.lodge_mapping_input(to_jsonb(m)) FROM access_input_approvals a "
                "JOIN tabular_ontology_mappings m ON m.id=a.mapping_id WHERE a.id=:id"
            ),
            {"id": approval_id},
        )
    revision, run = _next_sync(owner_engine, f, mapping_id)
    result = _admitted(owner_engine, f, mapping_id, rule_id, revision, run)
    assert result["admission"] == (approval_id,)
    assert result["guard"] == approval_id
    assert approval_id in result["current"]


def test_input_identity_keeps_unknown_and_nested_fields(owner_engine):
    with Session(owner_engine) as session:
        for change in (
            {"future_input": True},
            {"mapping_config": {"updated_at": "column"}},
            {"mapping_config": {"source_writeback": "column"}},
            {"version": 2},
        ):
            assert session.scalar(
                text(
                    "SELECT public.lodge_mapping_input(CAST(:value AS jsonb)) "
                    "<> public.lodge_mapping_input('{}'::jsonb)"
                ),
                {"value": json.dumps(change)},
            )


def test_input_identity_ignores_what_does_not_change_the_records(owner_engine):
    with Session(owner_engine) as session:
        for change in (
            {"schema_fingerprint": "changed"},
            {"name": "Renamed"},
            {"automatic_refresh_paused_at": "2026-12-23T00:00:00"},
            {"approved_at": "2026-12-23T00:00:00"},
            {"mapping_config": {"entity_type": "person", "schema_fingerprint": "changed"}},
        ):
            assert session.scalar(
                text(
                    "SELECT public.lodge_mapping_input(CAST(:base AS jsonb)||CAST(:value AS jsonb))"
                    "=public.lodge_mapping_input(CAST(:base AS jsonb))"
                ),
                {
                    "base": json.dumps({"mapping_config": {"entity_type": "person"}}),
                    "value": json.dumps(change),
                },
            )
