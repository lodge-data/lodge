"""Real runtime row copying cannot relabel or alter authenticated selected data."""

import hashlib
import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.tables.access import destination_rows as copy_rows
from backend.core.tables.access.row_provenance import ROW_PROVENANCE_COLUMN
from backend.core.tables.duckdb import read_datatable_arrow
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.data_access.table_row_access import (
    apply_table_row_rule,
    row_signer,
)
from backend.tests.integration.access.test_access_field_sources import field_schema as field_schema
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    _progress,
    complete_rule,
    save_rule,
    system,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    world as world,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def copied_world(world, monkeypatch, field_schema):
    return _copy_world(world, monkeypatch)


def _copy_world(w, monkeypatch):
    with system(monkeypatch), Session(w.owner_engine) as session:
        rule = save_rule(session, w, key="first", name="Copy source rows")
        apply_table_row_rule(session, w.f.project, rule, _progress(w, session))
        complete_rule(session, rule)
        source = session.get(DataTable, w.table_id)
        rows = read_datatable_arrow(session, source).to_pylist()
        destination = DataTable(
            project_id=w.f.project,
            tenant_id=w.f.tenant,
            display_name="Copied rows",
            pg_table_name=f"copy_{uuid.uuid4().hex}",
            columns=source.columns,
            row_count=0,
            storage_format=w.storage_format,
        )
        session.add(destination)
        session.commit()
        w.destination_id = destination.id
        w.rows = rows
    w.grant(w.f.first, w.f.second)
    w.user = AuthUser(
        user_id=w.f.principal.principal_id,
        email="copy@example.test",
        display_name="Copy",
        is_admin=True,
        tenant_id=w.f.tenant,
    )
    return w


def _copy(w, viewer, columns=("id", "score", "name")):
    destination = viewer.session.get(DataTable, w.destination_id)
    selection = copy_rows.selection_head(viewer.session, viewer.table, columns, operation="export")
    return copy_rows.prepare_destination_rows(
        viewer.session,
        viewer.table,
        destination,
        w.user,
        w.rows,
        columns,
        selection=selection,
    )


def test_runtime_mints_fresh_destination_macs_and_preserves_source_floors(
    copied_world, monkeypatch
):
    w = copied_world
    with w.as_viewer() as viewer:
        rows = _copy(w, viewer)
        assert [row["score"] for row in rows] == [row["score"] for row in w.rows]
        assert all(
            row[ROW_PROVENANCE_COLUMN] != old[ROW_PROVENANCE_COLUMN]
            for row, old in zip(rows, w.rows, strict=True)
        )
        viewer.session.commit()
        with pytest.raises(DBAPIError), viewer.session.begin_nested():
            viewer.session.execute(text("SELECT secret FROM lodge_private.table_row_signing_keys"))
    with system(monkeypatch), Session(w.owner_engine) as session:
        signer = row_signer(session, w.f.project, w.destination_id)
        assert all("lineage:" + str(w.table_id) in signer.sources(row)["read"] for row in rows)


@pytest.mark.parametrize(
    "swap",
    [
        "head",
        "manifest",
        "destination",
        "columns",
        "payload",
        "payload_bytes",
        "semantic_payload",
        "source_mac",
        "actor",
    ],
)
def test_receiver_rechecks_each_exact_binding_after_signing(copied_world, monkeypatch, swap):
    w = copied_world
    original_sign = copy_rows.sign_auth_assertion

    def sign(audience, claim):
        if swap == "head":
            claim = {**claim, "head": str(uuid.uuid4())}
        if swap == "manifest":
            claim = {**claim, "manifest": "0" * 64}
        payload, signature = original_sign(audience, claim)
        # Tampering occurs after signature creation, at the actual receiver call.
        return payload, signature

    monkeypatch.setattr(copy_rows, "sign_auth_assertion", sign)
    with w.as_viewer() as viewer:
        original_scalar = viewer.session.scalar

        def scalar(statement, params=None, *args, **kwargs):
            if "lodge_sign_table_destination_rows" in str(statement):
                params = dict(params)
                if swap == "payload_bytes":
                    params["rows"] = json.dumps(json.loads(params["rows"]), indent=2)
                if swap == "destination":
                    original_scalar(
                        text("UPDATE data_tables SET row_count=1 WHERE id=:id RETURNING id"),
                        {"id": w.destination_id},
                    )
                if swap in {"columns", "actor"}:
                    claim = json.loads(params["payload"])
                    if swap == "columns":
                        claim["columns"] = ["id"]
                    else:
                        claim["actor"] = str(uuid.uuid4())
                    params["payload"], params["signature"] = original_sign(
                        "lodge-db:table-destination-rows",
                        {
                            k: v
                            for k, v in claim.items()
                            if k not in {"v", "aud", "iat", "exp", "nonce"}
                        },
                    )
                if swap in {"payload", "semantic_payload", "source_mac"}:
                    evidence = json.loads(params["rows"])
                    if swap != "source_mac":
                        evidence[0]["destination_data"] = evidence[0]["destination_data"].replace(
                            '"0"', '"999"'
                        )
                    if swap == "source_mac":
                        evidence[0]["source_mac"] = "0" * 64
                    params["rows"] = json.dumps(evidence)
                    if swap in {"semantic_payload", "source_mac"}:
                        claim = json.loads(params["payload"])
                        claim["rows_sha256"] = hashlib.sha256(params["rows"].encode()).hexdigest()
                        params["payload"], params["signature"] = original_sign(
                            "lodge-db:table-destination-rows",
                            {
                                k: v
                                for k, v in claim.items()
                                if k not in {"v", "aud", "iat", "exp", "nonce"}
                            },
                        )
            return original_scalar(statement, params, *args, **kwargs)

        monkeypatch.setattr(viewer.session, "scalar", scalar)
        with pytest.raises(copy_rows.TableDestinationUnavailable):
            _copy(w, viewer)
        viewer.session.rollback()


def test_nonread_row_floor_is_retained_without_requiring_its_grant(copied_world, monkeypatch):
    w = copied_world
    with system(monkeypatch), Session(w.owner_engine) as session:
        rule = save_rule(session, w, key="second", name="Agent-only row restriction")
        session.execute(
            text(
                "UPDATE access_rules SET definition=jsonb_set(definition,'{operations}',"
                " '[\"agent\"]'::jsonb) WHERE id=:id"
            ),
            {"id": rule.id},
        )
        session.commit()
        from backend.modules.permissions.data_access.rule_store import get_rule

        rule = get_rule(session, w.f.project, rule.id)
        apply_table_row_rule(session, w.f.project, rule, _progress(w, session))
        complete_rule(session, rule)
        w.rows = read_datatable_arrow(session, session.get(DataTable, w.table_id)).to_pylist()[-1:]
    w.grant(w.f.first)
    with w.as_viewer() as viewer:
        copied = _copy(w, viewer)
        viewer.session.commit()
    with system(monkeypatch), Session(w.owner_engine) as session:
        sources = row_signer(session, w.f.project, w.destination_id).sources(copied[0])
        requirement = uuid.UUID(sources["agent"]["lineage:" + str(w.table_id)])
        scopes = session.scalar(
            text("SELECT scope_requirements FROM access_tuples WHERE id=:id"), {"id": requirement}
        )
        assert any(
            clause["dimension_id"] == str(w.f.dimension)
            and clause["acceptable_keys"] == [str(w.f.second)]
            for clause in scopes
        ), scopes
        assert copied[0]["id"] == 9


def test_selected_values_keep_nul_unicode_nullable_int_and_exact_large_integer(
    world, monkeypatch, field_schema
):
    import pandas as pd
    import pyarrow as pa

    from backend.core.tables.transactions import commit_snapshot

    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        source = session.get(DataTable, w.table_id)
        original = read_datatable_arrow(session, source)
        original = original.set_column(
            original.column_names.index("id"),
            "id",
            pa.array([2**60 + 1, *range(1, 10)], type=pa.int64()),
        )
        original = original.set_column(
            original.column_names.index("score"),
            "score",
            pa.array([None, *range(1, 10)], type=pa.int64()),
        )
        original = original.set_column(
            original.column_names.index("name"), "name", pa.array(["nul\0é𐐷", *list("bcdefghij")])
        )
        commit_snapshot(
            session,
            datatable_id=source.id,
            df=original.to_pandas(types_mapper=pd.ArrowDtype),
            schema_snapshot=source.columns,
            idempotency_key="lossless-copy",
        )
        session.commit()
    w = _copy_world(w, monkeypatch)
    with w.as_viewer() as viewer:
        copied = _copy(w, viewer)
        assert copied[0]["id"] == 2**60 + 1
        assert copied[0]["score"] is None
        assert copied[0]["name"] == "nul\0é𐐷"
        viewer.session.commit()
    with system(monkeypatch), Session(w.owner_engine) as session:
        assert row_signer(session, w.f.project, w.destination_id).sources(copied[0])


def test_live_grant_withdrawal_after_read_refuses_copy_without_exposing_row_values(
    copied_world, monkeypatch
):
    w = copied_world
    original = copy_rows.sign_auth_assertion

    def revoked(audience, claim):
        signed = original(audience, claim)
        # Admission pins the project through the transaction. Revocation can
        # commit after that transaction ends, and its old receipt must fail.
        viewer.session.commit()
        w.grant()
        return signed

    monkeypatch.setattr(copy_rows, "sign_auth_assertion", revoked)
    with w.as_viewer() as viewer:
        with pytest.raises(copy_rows.TableDestinationUnavailable) as error:
            _copy(w, viewer)
        assert "source_data" not in str(error.value)
        assert "source_mac" not in str(error.value)
        viewer.session.rollback()


def test_omitting_a_source_envelope_never_converts_it_into_an_open_row(copied_world):
    from backend.core.tables.access.row_provenance import InvalidRowProvenance

    w = copied_world
    w.rows = [{k: v for k, v in w.rows[0].items() if k != ROW_PROVENANCE_COLUMN}]
    with w.as_viewer() as viewer:
        with pytest.raises(InvalidRowProvenance):
            _copy(w, viewer)


def test_receiver_receipt_cannot_cross_commit_with_unchanged_source(copied_world, monkeypatch):
    w = copied_world
    original = copy_rows.sign_auth_assertion

    def ended_transaction(audience, claim):
        signed = original(audience, claim)
        viewer.session.commit()
        return signed

    monkeypatch.setattr(copy_rows, "sign_auth_assertion", ended_transaction)
    with w.as_viewer() as viewer:
        with pytest.raises(copy_rows.TableDestinationUnavailable):
            _copy(w, viewer)
        viewer.session.rollback()


def test_empty_selected_population_can_copy_its_metadata_without_fabricating_rows(copied_world):
    w = copied_world
    w.rows = []
    with w.as_viewer() as viewer:
        assert _copy(w, viewer) == []
        viewer.session.commit()


def test_selected_column_floors_stay_on_destination_columns(copied_world, monkeypatch):
    from backend.core.tables.access.metadata import table_metadata
    from backend.modules.permissions.data_access.store import intern_requirements
    from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement

    w = copied_world
    with system(monkeypatch), Session(w.owner_engine) as session:
        required = intern_requirements(
            session,
            w.f.project,
            AccessRequirements(
                frozenset({ScopeRequirement(w.f.dimension, frozenset({w.f.second}))})
            ),
        )
        session.execute(
            text(
                "SELECT lodge_private.set_access_field_contribution(:p,'direct',:s,"
                "'datatable',:s,'score',:t)"
            ),
            {"p": w.f.project, "s": w.table_id, "t": required},
        )
        session.execute(
            text(
                "INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,"
                "target_id,operation,property_name,source_kind,source_id,tuple_id) "
                "VALUES(:p,'datatable',:s,'agent','score','lineage',:s,:t)"
            ),
            {"p": w.f.project, "s": w.table_id, "t": required},
        )
        session.commit()
    with w.as_viewer() as viewer:
        copied = _copy(w, viewer)
        viewer.session.commit()
    with system(monkeypatch), Session(w.owner_engine) as session:
        destination = session.get(DataTable, w.destination_id)
        assert (
            session.scalar(
                text("SELECT access_tuple_id FROM data_tables WHERE id=:id"),
                {"id": destination.id},
            )
            is None
        )
        assert (
            session.scalar(
                text(
                    "SELECT access_tuple_id FROM access_column_requirements "
                    "WHERE datatable_id=:id AND column_name='score'"
                ),
                {"id": destination.id},
            )
            == required
        )
        assert (
            session.scalar(
                text(
                    "SELECT tuple_id FROM lodge_private.operation_rule_contributions "
                    "WHERE target_id=:id AND operation='agent' AND property_name='score'"
                ),
                {"id": destination.id},
            )
            == required
        )
        # The newly captured column floor is independent of the row's legacy
        # and rule-owned requirements, so unrelated cells remain available.
        row_sources = row_signer(session, w.f.project, destination.id).sources(copied[0])
        row_required = uuid.UUID(row_sources["read"]["lineage:" + str(w.table_id)])
        assert row_required != required
        assert uuid.UUID(row_sources["agent"]["lineage:" + str(w.table_id)]) != required
    w.grant(w.f.first)
    with w.as_viewer() as viewer:
        metadata = table_metadata(viewer.session, viewer.session.get(DataTable, w.destination_id))
        assert [c["name"] for c in metadata.columns] == ["id", "name"]
