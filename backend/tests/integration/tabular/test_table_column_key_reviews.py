"""Source-backed upgrades preserve exact Unicode columns or deny unresolved data."""

import json
import uuid
from datetime import UTC, datetime

import pyarrow as pa
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.tables.duckdb import read_datatable_arrow
from backend.core.tables.transactions import commit_snapshot
from backend.models.tables.data_tables import DataTable
from backend.models.tables.schema_snapshots import DataTableSchemaSnapshot
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.classification_instances import (
    project_effects,
    replace_effects,
)
from backend.modules.permissions.data_access.column_key_reviews import (
    assert_table_column_keys_ready,
    review_table_column_keys,
)
from backend.modules.permissions.data_access.evaluation import ClassificationResult
from backend.modules.permissions.data_access.operation_requirements import (
    admitted_tuple_evidence,
    set_rule_operations,
)
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.tabular.test_governed_table_reader import access_fixture as access_fixture
from backend.tests.integration.tabular.test_governed_table_reader import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.integration.tabular.test_governed_table_reader import world as world
from backend.tests.integration.tabular.test_table_row_rule_backfill import system

pytestmark = pytest.mark.integration


def _prepare(session, w, name="Straße", public="STRASSE"):
    table = session.get(DataTable, w.table_id)
    rows = read_datatable_arrow(session, table)
    rows = rows.rename_columns([name if n == "score" else n for n in rows.column_names])
    rows = rows.append_column(public, pa.array(range(10)))
    schema = [{**c, "name": name if c["name"] == "score" else c["name"]} for c in table.columns]
    schema.append({"name": public, "type": "BIGINT"})
    commit_snapshot(
        session,
        datatable_id=table.id,
        df=rows.to_pandas(),
        schema_snapshot=schema,
        idempotency_key="column-key-source",
    )
    session.add(
        DataTableSchemaSnapshot(
            tenant_id=w.f.tenant,
            project_id=w.f.project,
            datatable_id=table.id,
            schema_snapshot=schema,
            captured_at=datetime.now(UTC),
        )
    )
    session.flush()
    return table


def _rule(session, w, names, operations=("export",)):
    identifier = uuid.uuid4()
    definition = {
        "kind": "classification",
        "selector": {"asset_kinds": ["datatable"]},
        "scopes": [
            {
                "dimension_id": str(w.f.dimension),
                "values": {"source": "constant", "values": ["first"]},
            }
        ],
        "properties": names,
        "operations": list(operations),
    }
    session.execute(
        text(
            "INSERT INTO access_rules(id,tenant_id,project_id,kind,name,definition,"
            "watch_kinds,applied_version) VALUES(:id,:t,:p,'classification','Columns',"
            "CAST(:definition AS jsonb),ARRAY['datatable'],1)"
        ),
        {"id": identifier, "t": w.f.tenant, "p": w.f.project, "definition": json.dumps(definition)},
    )
    return identifier


def _requirement(w, key=None):
    return AccessRequirements(
        frozenset({ScopeRequirement(w.f.dimension, frozenset({key or w.f.first}))})
    )


def _legacy(session, w, rule, name):
    requirement = intern_requirements(session, w.f.project, _requirement(w))
    session.execute(
        text(
            "INSERT INTO lodge_private.operation_rule_contributions(project_id,"
            "target_kind,target_id,operation,property_name,source_id,tuple_id) "
            "VALUES(:p,'datatable',:id,'export',:name,:rule,:tuple)"
        ),
        {"p": w.f.project, "id": w.table_id, "name": name, "rule": rule, "tuple": requirement},
    )
    return requirement


@pytest.mark.parametrize("name,public", [("Straße", "STRASSE"), ("İ", "OTHER")])
def test_existing_effect_repairs_only_its_original_applied_source(world, monkeypatch, name, public):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        table = _prepare(session, w, name, public)
        rule = _rule(session, w, [name])
        required = _legacy(session, w, rule, name.casefold())
        session.commit()
        with pytest.raises(DBAPIError):
            assert_table_column_keys_ready(session)
        session.rollback()
        reviewed = review_table_column_keys(session, w.f.project, table.id)
        assert reviewed["status"] == "repaired" and reviewed["changed"] == 1
        stored = session.execute(
            text(
                "SELECT property_name,tuple_id,original_property_names "
                "FROM lodge_private.operation_rule_contributions "
                "WHERE source_id=:rule"
            ),
            {"rule": rule},
        ).one()
        expected = session.scalar(text("SELECT pg_catalog.lower(:name)"), {"name": name})
        assert stored == (expected, required, [name])
        assert name in [c["name"] for c in session.get(DataTable, w.table_id).columns]
        audit = session.scalar(
            text("SELECT before_evidence FROM lodge_private.table_column_key_reviews WHERE id=:id"),
            reviewed,
        )
        assert audit["operations"][0]["property_name"] == name.casefold()
        assert audit["rules"][0]["definition"]["properties"] == [name]
        assert audit["tuples"][0]["id"] == str(required)
        assert audit["tables"] and audit["schemas"]
        assert_table_column_keys_ready(session)
        session.commit()
    with w.as_viewer() as v:
        with pytest.raises(DBAPIError):
            admitted_tuple_evidence(
                v.session, w.f.project, AssetKind.DATATABLE, w.table_id, "export", properties=[name]
            )
        v.session.rollback()
        assert not admitted_tuple_evidence(
            v.session, w.f.project, AssetKind.DATATABLE, w.table_id, "export", properties=[public]
        )


def test_ambiguous_old_keys_hold_reads_and_operations_until_actual_source_rerun(world, monkeypatch):
    w = world
    w.grant(w.f.first)
    with system(monkeypatch), Session(w.owner_engine) as session:
        _prepare(session, w)
        rule = _rule(session, w, ["Straße", "STRASSE"])
        required = _legacy(session, w, rule, "strasse")
        session.commit()
        assert (
            session.scalar(
                text("SELECT count(*) FROM datatable_schema_snapshots WHERE datatable_id=:id"),
                {"id": w.table_id},
            )
            == 1
        )
        result = review_table_column_keys(session, w.f.project, w.table_id)
        assert result["status"] == "quarantined" and result["changed"] == 0
        audit = session.scalar(
            text("SELECT before_evidence FROM lodge_private.table_column_key_reviews WHERE id=:id"),
            result,
        )
        assert audit["schemas"][0]["schema_snapshot"] == session.get(DataTable, w.table_id).columns
        assert audit["operations"][0]["tuple_id"] == str(required)
        assert session.execute(
            text(
                "SELECT property_name,tuple_id FROM "
                "lodge_private.operation_rule_contributions WHERE source_id=:rule"
            ),
            {"rule": rule},
        ).one() == ("strasse", required)
        session.commit()
        with pytest.raises(DBAPIError):
            assert_table_column_keys_ready(session)
        session.rollback()
    with w.as_viewer() as v:
        assert v.table is None
        assert not v.session.execute(
            text("SELECT id FROM datatable_schema_snapshots WHERE datatable_id=:id"),
            {"id": w.table_id},
        ).all()
        for operation in ("write", "export", "embed", "agent", "aggregate"):
            with pytest.raises(DBAPIError):
                admitted_tuple_evidence(
                    v.session,
                    w.f.project,
                    AssetKind.DATATABLE,
                    w.table_id,
                    operation,
                    properties=["STRASSE"],
                )
            v.session.rollback()
    with system(monkeypatch), Session(w.owner_engine) as session:
        # This is the actual owner classification writer, not a maintenance guess.
        set_rule_operations(
            session,
            w.f.project,
            AssetKind.DATATABLE,
            w.table_id,
            rule,
            frozenset({"export"}),
            AccessRequirements(),
            {"Straße": _requirement(w), "STRASSE": _requirement(w)},
        )
        session.execute(
            text(
                "INSERT INTO lodge_private.access_record_holds(project_id,target_kind,"
                "target_id,rule_id,instance_id,operations) VALUES(:p,'datatable',:id,"
                ":rule,:id,ARRAY['export'])"
            ),
            {"p": w.f.project, "id": w.table_id, "rule": rule},
        )
        result = review_table_column_keys(session, w.f.project, w.table_id)
        assert result["status"] == "verified"
        holds = (
            session.execute(
                text("SELECT rule_id FROM lodge_private.access_record_holds WHERE project_id=:p"),
                {"p": w.f.project},
            )
            .scalars()
            .all()
        )
        assert holds == [rule]
        assert_table_column_keys_ready(session)
        session.commit()
    with w.as_viewer() as v:
        assert v.table is not None


def test_legacy_rename_collision_retains_both_tuples_and_requires_current_review(
    world, monkeypatch
):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        _prepare(session, w)
        rule = _rule(session, w, ["Straße"])
        _legacy(session, w, rule, "strasse")
        second = intern_requirements(session, w.f.project, _requirement(w, w.f.second))
        session.execute(
            text(
                "INSERT INTO lodge_private.operation_rule_contributions(project_id,"
                "target_kind,target_id,operation,property_name,source_id,tuple_id) "
                "VALUES(:p,'datatable',:id,'export','straße',:rule,:tuple)"
            ),
            {"p": w.f.project, "id": w.table_id, "rule": rule, "tuple": second},
        )
        assert review_table_column_keys(session, w.f.project, w.table_id)["status"] == "repaired"
        assert_table_column_keys_ready(session)
        before = session.scalar(text("SELECT count(*) FROM lodge_private.table_column_key_reviews"))
        session.execute(
            text("UPDATE access_rules SET name='Renamed' WHERE id=:rule"), {"rule": rule}
        )
        # The validator is read-only and cannot reuse evidence from changed source metadata.
        with pytest.raises(DBAPIError), session.begin_nested():
            assert_table_column_keys_ready(session)
        assert (
            session.scalar(text("SELECT count(*) FROM lodge_private.table_column_key_reviews"))
            == before
        )
        assert review_table_column_keys(session, w.f.project, w.table_id)["status"] == "verified"
        session.commit()
    w.grant(w.f.first)
    with w.as_viewer() as v:
        with pytest.raises(DBAPIError):
            admitted_tuple_evidence(
                v.session,
                w.f.project,
                AssetKind.DATATABLE,
                w.table_id,
                "export",
                properties=["Straße"],
            )
    w.grant(w.f.first, w.f.second)
    with w.as_viewer() as v:
        assert admitted_tuple_evidence(
            v.session, w.f.project, AssetKind.DATATABLE, w.table_id, "export", properties=["Straße"]
        )


@pytest.mark.parametrize("writer", ["properties", "instances"])
@pytest.mark.parametrize("name", ["Straße", "İ"])
def test_read_column_writers_preserve_db_keys_and_source_spelling(world, monkeypatch, writer, name):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        _prepare(session, w, name, "OTHER")
        rule = _rule(session, w, [name], ("read",))
        properties = {name: _requirement(w)}
        if writer == "properties":
            set_rule_properties(
                session, w.f.project, AssetKind.DATATABLE, w.table_id, rule, properties
            )
        else:
            logical = replace_effects(
                session,
                w.f.project,
                AssetKind.DATATABLE,
                w.table_id,
                rule,
                frozenset({"read"}),
                ClassificationResult(AccessRequirements(), properties),
            ).logical
            project_effects(session, w.f.project, AssetKind.DATATABLE, logical, rule)
        expected = session.scalar(text("SELECT pg_catalog.lower(:name)"), {"name": name})
        assert session.execute(
            text("SELECT column_name FROM access_column_requirements WHERE datatable_id=:id"),
            {"id": w.table_id},
        ).scalars().all() == [expected]
        assert session.execute(
            text(
                "SELECT original_property_names FROM lodge_private.property_rule_contributions "
                "WHERE rule_id=:rule"
            ),
            {"rule": rule},
        ).scalar_one() == [name]
        session.commit()


def test_same_db_column_key_combines_all_requirements_and_originals(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        _prepare(session, w, "İ", "i")
        rule = _rule(session, w, ["İ", "i"])
        set_rule_operations(
            session,
            w.f.project,
            AssetKind.DATATABLE,
            w.table_id,
            rule,
            frozenset({"export"}),
            AccessRequirements(),
            {"İ": _requirement(w), "i": _requirement(w, w.f.second)},
        )
        row = session.execute(
            text(
                "SELECT property_name,original_property_names "
                "FROM lodge_private.operation_rule_contributions WHERE source_id=:rule"
            ),
            {"rule": rule},
        ).one()
        assert row.property_name == "i" and set(row.original_property_names) == {"İ", "i"}
        assert review_table_column_keys(session, w.f.project, w.table_id)["status"] == "verified"
        session.commit()
    w.grant(w.f.first)
    with w.as_viewer() as v:
        with pytest.raises(DBAPIError):
            admitted_tuple_evidence(
                v.session, w.f.project, AssetKind.DATATABLE, w.table_id, "export", properties=["İ"]
            )
    w.grant(w.f.first, w.f.second)
    with w.as_viewer() as v:
        assert admitted_tuple_evidence(
            v.session, w.f.project, AssetKind.DATATABLE, w.table_id, "export", properties=["İ"]
        )


def test_request_role_cannot_read_or_certify_column_repair(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        _prepare(session, w)
        rule = _rule(session, w, ["Straße", "STRASSE"])
        _legacy(session, w, rule, "strasse")
        assert review_table_column_keys(session, w.f.project, w.table_id)["status"] == "quarantined"
        session.commit()
    with w.as_viewer() as v:
        for statement in (
            "SELECT * FROM lodge_private.table_column_key_reviews",
            "SELECT lodge_private.assert_table_column_keys_ready()",
            "SELECT lodge_private.record_table_column_key_review(:p,:id,'{}','{}','[]','verified')",
        ):
            with pytest.raises(DBAPIError) as error:
                v.session.execute(text(statement), {"p": w.f.project, "id": w.table_id})
            assert error.value.orig.pgcode == "42501"
            v.session.rollback()


def test_instance_repair_cannot_borrow_another_instances_schema(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        _prepare(session, w)
        rule = _rule(session, w, ["Straße"], ("read",))
        replace_effects(
            session,
            w.f.project,
            AssetKind.DATATABLE,
            w.table_id,
            rule,
            frozenset({"read"}),
            ClassificationResult(AccessRequirements(), {"Straße": _requirement(w)}),
        )
        missing_instance = uuid.uuid4()
        session.execute(
            text(
                "UPDATE lodge_private.classification_instance_effects SET "
                "instance_id=:missing,property_name='strasse',original_property_names=NULL "
                "WHERE project_id=:p AND rule_id=:rule"
            ),
            {"missing": missing_instance, "p": w.f.project, "rule": rule},
        )
        result = review_table_column_keys(session, w.f.project, w.table_id)
        assert result["status"] == "quarantined" and result["changed"] == 0
        assert result["issues"][0]["row"]["instance_id"] == str(missing_instance)
        assert (
            session.scalar(
                text(
                    "SELECT property_name FROM lodge_private.classification_instance_effects "
                    "WHERE project_id=:p AND rule_id=:rule"
                ),
                {"p": w.f.project, "rule": rule},
            )
            == "strasse"
        )


@pytest.mark.parametrize("locked_table", ["data_tables", "access_rules"])
def test_maintenance_refuses_contention_without_partial_repair(world, monkeypatch, locked_table):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        _prepare(session, w)
        rule = _rule(session, w, ["Straße"])
        _legacy(session, w, rule, "strasse")
        session.commit()
        with w.owner_engine.connect() as writer:
            writer.execute(
                text(f"SELECT id FROM {locked_table} WHERE id=:id FOR UPDATE"),
                {"id": w.table_id if locked_table == "data_tables" else rule},
            )
            session.execute(text("SET LOCAL statement_timeout='750ms'"))
            with pytest.raises(DBAPIError) as error:
                review_table_column_keys(session, w.f.project, w.table_id)
            assert error.value.orig.pgcode == "55P03"
            session.rollback()
            assert not session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.table_column_key_reviews "
                    "WHERE project_id=:p"
                ),
                {"p": w.f.project},
            )
            assert (
                session.scalar(
                    text(
                        "SELECT property_name FROM lodge_private.operation_rule_contributions "
                        "WHERE project_id=:p AND source_id=:rule"
                    ),
                    {"p": w.f.project, "rule": rule},
                )
                == "strasse"
            )
            session.rollback()
            writer.rollback()
        result = review_table_column_keys(session, w.f.project, w.table_id)
        assert result["status"] == "repaired" and result["changed"] == 1
