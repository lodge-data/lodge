"""Actorless runs use a real reviewed delegate and recheck live controls at DML."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.lineage.service.edges import delete_edge
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.grant_inputs import grant_input_writer
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import GrantRule, PrincipalSelector
from backend.tests.integration.access.test_marking_lineage_authority import _cleanup, _prepare
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.marking_operators import _as, settle_markings


def _reviewed_run(owner, f, edge):
    actor = uuid.UUID(f.principal.principal_id)
    with _as(owner, f) as session:
        session.execute(
            text("UPDATE access_key_authorities SET may_grant=true WHERE key_id=:key"),
            {"key": f.marking},
        )
        rule = create_rule(
            session,
            f.project,
            Actor(actor),
            name="Reviewed mapping delegate",
            rule=GrantRule(
                selector=PrincipalSelector(
                    source="direct", principal_kind="user", principal_id=str(actor)
                ),
                clearances=(f.marking,),
            ),
        )
        table = DataTable(
            tenant_id=f.tenant,
            project_id=f.project,
            display_name="Reviewed source",
            pg_table_name=f"reviewed_{uuid.uuid4().hex}",
        )
        session.add(table)
        session.flush()
        transaction = DataTableTransaction(
            tenant_id=f.tenant,
            datatable_id=table.id,
            transaction_type="snapshot",
            parquet_object_key="test/complete-source.parquet",
            idempotency_key=uuid.uuid4().hex,
            committed_at=utcnow(),
            committed_by=actor,
        )
        session.add(transaction)
        session.flush()
        mapping = TabularOntologyMapping(
            tenant_id=f.tenant,
            project_id=f.project,
            datatable_id=table.id,
            name="Reviewed mapping",
            schema_fingerprint="a" * 64,
        )
        materialization = AssetMaterialization(
            tenant_id=f.tenant,
            project_id=f.project,
            asset_kind="datatable",
            asset_id=table.id,
            metadata_json={"transaction_id": str(transaction.id)},
        )
        session.add_all([mapping, materialization])
        session.flush()
        run = TabularOntologyMaterializationRun(
            tenant_id=f.tenant,
            project_id=f.project,
            datatable_id=table.id,
            mapping_id=mapping.id,
            source_transaction_id=transaction.id,
            schema_fingerprint="a" * 64,
            actor_id=None,
            lease_token=uuid.uuid4(),
            lease_expires_at=utcnow() + timedelta(minutes=10),
        )
        session.add(run)
        session.flush()
        session.execute(
            text(
                "INSERT INTO "
                "access_input_approvals(tenant_id,project_id,rule_id,rule_v"
                "ersion,actor_id,source_kind,mapping_id,materialization_id,"
                "source_snapshot,completed_at) SELECT "
                ":t,:p,:rule,1,:actor,'mapping',m.id,a.id,jsonb_build_objec"
                "t('mapping',to_jsonb(m),'materialization',to_jsonb(a)),now"
                "() FROM tabular_ontology_mappings m JOIN "
                "asset_materializations a ON a.id=:a WHERE m.id=:m"
            ),
            {
                "t": f.tenant,
                "p": f.project,
                "rule": rule.id,
                "actor": actor,
                "m": mapping.id,
                "a": materialization.id,
            },
        )
        result = {
            "kind": "asset_edge",
            "target_ids": [edge],
            "run_id": run.id,
            "lease_token": run.lease_token,
            "mapping_id": mapping.id,
            "materialization_id": materialization.id,
        }
        session.commit()
        settle_markings(owner)
        return result


@pytest.mark.parametrize("change", [None, "cancel", "lease", "source"])
def test_reviewed_actorless_run_rechecks_cancel_lease_and_source_before_edge_removal(
    engine,
    owner_engine,
    access_fixture,
    change,
):
    f = access_fixture
    edge, child, _, assignment = _prepare(engine, owner_engine, f, remove=True)
    arguments = _reviewed_run(owner_engine, f, edge)
    try:
        with Session(owner_engine) as session:
            with grant_input_writer(session, f.project, None, **arguments):
                edge_record = session.get(AssetEdge, edge)
                assert edge_record is not None
                if change in {"cancel", "lease"}:
                    with owner_engine.begin() as control:
                        statement = (
                            "cancel_requested_at=now()"
                            if change == "cancel"
                            else "lease_token=gen_random_uuid()"
                        )
                        control.execute(
                            text(
                                "UPDATE tabular_ontology_materialization_runs SET "
                                f"{statement} WHERE id=:id"
                            ),
                            {"id": arguments["run_id"]},
                        )
                elif change == "source":
                    session.execute(
                        text(
                            "UPDATE tabular_ontology_mappings SET "
                            "mapping_config=jsonb_build_object('changed',true) WHERE "
                            "id=:id"
                        ),
                        {"id": arguments["mapping_id"]},
                    )
                if change is None:
                    delete_edge(session, edge_record)
                    # Publication owns the exact run row through commit. A
                    # later cancellation serializes after this valid write.
                    with owner_engine.connect() as control:
                        control.execute(text("SET LOCAL lock_timeout='100ms'"))
                        with pytest.raises(DBAPIError, match="lock timeout"):
                            control.execute(
                                text(
                                    "UPDATE tabular_ontology_materialization_runs SET "
                                    "cancel_requested_at=now() WHERE id=:id"
                                ),
                                {"id": arguments["run_id"]},
                            )
                        control.rollback()
                    session.commit()
                    settle_markings(owner_engine)
                else:
                    with pytest.raises(
                        DBAPIError, match="cancelled, lost its lease or changed its reviewed source"
                    ):
                        delete_edge(session, edge_record)
                    session.rollback()
        with Session(owner_engine) as session:
            remaining = session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.steward_markings WHERE "
                    "target_id=:id AND removed_at IS NULL"
                ),
                {"id": child},
            )
            assert remaining == (0 if change is None else 1)
    finally:
        _cleanup(engine, owner_engine, f, assignment)
