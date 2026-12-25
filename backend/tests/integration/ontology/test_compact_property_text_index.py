"""Real PostgreSQL result, collision-recheck and online replacement coverage."""

import importlib
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, select, text
from sqlalchemy.schema import CreateIndex

from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.modules.ontology import property_filters


@pytest.fixture()
def property_index_connection(database_url):
    isolated = create_engine(database_url)
    schema = f"compact_text_{uuid.uuid4().hex}"
    scope = {key: uuid.uuid4() for key in ("project_id", "tenant_id", "project_branch_id")}
    try:
        with isolated.connect() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.execute(
                text(
                    "CREATE TABLE ontology_property_values (id uuid PRIMARY KEY, project_id uuid, "
                    "tenant_id uuid, project_branch_id uuid, entity_id uuid, relationship_id uuid, "
                    "property_name text, value_text text)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO ontology_property_values SELECT gen_random_uuid(), :project_id, "
                    ":tenant_id,:project_branch_id,gen_random_uuid(),NULL,'key','value-'||n "
                    "FROM generate_series(1,10000) n"
                ),
                scope,
            )
            indexes = {index.name: index for index in OntologyPropertyValue.__table__.indexes}
            for name in (
                "ix_ontology_prop_values_text",
                "ix_ontology_prop_values_text_exact_short",
                "ix_ontology_prop_values_relationship_text_exact_short",
            ):
                connection.execute(CreateIndex(indexes[name]))
            connection.execute(text("ANALYZE ontology_property_values"))
            connection.commit()
            yield connection, scope
    finally:
        with isolated.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        isolated.dispose()


def query(scope, values):
    table = OntologyPropertyValue.__table__
    return (
        select(table.c.value_text)
        .where(
            *(table.c[key].is_not_distinct_from(value) for key, value in scope.items()),
            table.c.property_name == "key",
            table.c.entity_id.is_not(None),
            property_filters.text_property_match_clause(table.c.value_text, values),
        )
        .order_by(table.c.value_text)
    )


@pytest.mark.parametrize(
    "values,expected",
    [
        (["value-42"], ["value-42"]),
        (["value-42", "value-91"], ["value-42", "value-91"]),
        (["absent"], []),
        ([], []),
    ],
)
def test_compact_equality_and_membership_results(property_index_connection, values, expected):
    connection, scope = property_index_connection
    assert list(connection.execute(query(scope, values)).scalars()) == expected


@pytest.mark.parametrize("field", ["project_id", "tenant_id", "project_branch_id"])
def test_exact_scope_excludes_other_scope(property_index_connection, field):
    connection, scope = property_index_connection
    assert not list(connection.execute(query({**scope, field: uuid.uuid4()}, ["value-42"])))


def test_null_scopes_and_long_text_remain_exact(property_index_connection):
    connection, scope = property_index_connection
    scope.update(tenant_id=None, project_branch_id=None)
    long_value = "lineage é\n" * 1000
    connection.execute(
        text(
            "INSERT INTO ontology_property_values VALUES (gen_random_uuid(),:project_id,"
            ":tenant_id,:project_branch_id,gen_random_uuid(),NULL,'key',:value)"
        ),
        {**scope, "value": long_value},
    )
    connection.execute(
        text(
            "INSERT INTO ontology_property_values VALUES (gen_random_uuid(),:project_id,"
            ":tenant_id,:project_branch_id,gen_random_uuid(),NULL,'key',NULL)"
        ),
        scope,
    )
    assert list(connection.execute(query(scope, [long_value])).scalars()) == [long_value]
    assert not list(connection.execute(query(scope, ["value-42"])))


@pytest.mark.parametrize(
    "values,expected", [(["absent"], []), (["value-42", "absent"], ["value-42"])]
)
def test_digest_collision_candidates_recheck_actual_text(
    property_index_connection, monkeypatch, values, expected
):
    connection, scope = property_index_connection
    digest = property_filters._text_hash("value-42")
    monkeypatch.setattr(property_filters, "_text_hash", lambda _value: digest)
    assert list(connection.execute(query(scope, values)).scalars()) == expected


@pytest.mark.parametrize("values", [["value-42"], ["value-42", "value-91"]])
def test_actual_predicate_uses_covering_short_text_index(property_index_connection, values):
    connection, scope = property_index_connection
    # Ordinary equality scope matches the production predicate and supplies the
    # index leading keys; nullable scope correctness is exercised separately.
    table = OntologyPropertyValue.__table__
    statement = select(table.c.value_text).where(
        *(table.c[key] == value for key, value in scope.items()),
        table.c.property_name == "key",
        table.c.entity_id.is_not(None),
        property_filters.text_property_match_clause(table.c.value_text, values),
    )
    sql = str(statement.compile(dialect=connection.dialect, compile_kwargs={"literal_binds": True}))
    connection.execute(text("SET LOCAL enable_seqscan = off"))
    plan = connection.execute(text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql)).scalar_one()
    nodes = [plan[0]["Plan"]]
    while nodes:
        node = nodes.pop()
        if node.get("Index Name") == "ix_ontology_prop_values_text_exact_short":
            assert "value_text" in node["Index Cond"]
            break
        nodes.extend(node.get("Plans", []))
    else:
        pytest.fail(f"Expected covering short-text index: {plan}")


def test_relationship_predicate_uses_relationship_covering_index(
    property_index_connection,
):
    connection, scope = property_index_connection
    relationship_id = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO ontology_property_values VALUES (gen_random_uuid(),:project_id,"
            ":tenant_id,:project_branch_id,NULL,:relationship_id,'key','relationship-value')"
        ),
        {**scope, "relationship_id": relationship_id},
    )
    connection.commit()
    connection.execute(text("ANALYZE ontology_property_values"))
    table = OntologyPropertyValue.__table__
    statement = select(table.c.relationship_id).where(
        *(table.c[key] == value for key, value in scope.items()),
        table.c.property_name == "key",
        table.c.relationship_id.is_not(None),
        property_filters.text_property_match_clause(table.c.value_text, ["relationship-value"]),
    )
    sql = str(statement.compile(dialect=connection.dialect, compile_kwargs={"literal_binds": True}))
    connection.execute(text("SET LOCAL enable_seqscan = off"))
    plan = connection.execute(text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql)).scalar_one()
    nodes = [plan[0]["Plan"]]
    while nodes:
        node = nodes.pop()
        if node.get("Index Name") == "ix_ontology_prop_values_relationship_text_exact_short":
            assert "value_text" in node["Index Cond"]
            break
        nodes.extend(node.get("Plans", []))
    else:
        pytest.fail(f"Expected relationship covering short-text index: {plan}")


def test_online_upgrade_retry_and_downgrade(property_index_connection, monkeypatch):
    connection, _scope = property_index_connection
    migration = importlib.import_module(
        "backend.migrations.versions.0544_lean_property_filter_indexes"
    )
    connection.execute(
        text(
            "ALTER TABLE ontology_property_values ADD COLUMN value_number numeric, "
            "ADD COLUMN value_date date, ADD COLUMN value_boolean boolean"
        )
    )
    connection.commit()
    context = MigrationContext.configure(connection)
    monkeypatch.setattr(migration, "op", Operations(context))
    with context.begin_transaction():
        migration.downgrade()
    legacy = connection.execute(
        text("SELECT pg_get_indexdef(to_regclass('ix_ontology_prop_values_text'))")
    ).scalar_one()
    assert "INCLUDE (entity_id, relationship_id)" in legacy
    for kind in ("number", "date", "boolean"):
        definition = connection.execute(
            text("SELECT pg_get_indexdef(to_regclass(:name))"),
            {"name": f"ix_ontology_prop_values_{kind}"},
        ).scalar_one()
        assert "INCLUDE (entity_id, relationship_id)" in definition
    connection.commit()
    for _ in range(2):
        with context.begin_transaction():
            migration.upgrade()
    definition, valid = connection.execute(
        text(
            "SELECT pg_get_indexdef(indexrelid), indisvalid FROM pg_index "
            "WHERE indexrelid=to_regclass('ix_ontology_prop_values_text')"
        )
    ).one()
    assert "md5(value_text)" in definition and "::uuid" not in definition
    assert "INCLUDE" not in definition and valid
    for kind in ("number", "date", "boolean"):
        definition, valid = connection.execute(
            text(
                "SELECT pg_get_indexdef(indexrelid),indisvalid FROM pg_index "
                "WHERE indexrelid=to_regclass(:name)"
            ),
            {"name": f"ix_ontology_prop_values_{kind}"},
        ).one()
        assert "INCLUDE" not in definition and valid
        assert f"value_{kind}" in definition
    assert (
        connection.execute(text("SELECT count(*) FROM ontology_property_values")).scalar_one()
        == 10000
    )
    assert (
        connection.execute(
            text("SELECT to_regclass('ix_ontology_prop_values_text_compact_build')")
        ).scalar_one()
        is None
    )


def test_short_text_covering_index_migration_is_online_and_retriable(
    property_index_connection, monkeypatch
):
    connection, _scope = property_index_connection
    migration = importlib.import_module(
        "backend.migrations.versions.0561_property_value_exact_text_index"
    )
    context = MigrationContext.configure(connection)
    monkeypatch.setattr(migration, "op", Operations(context))
    with context.begin_transaction():
        migration.downgrade()
    for _ in range(2):
        with context.begin_transaction():
            migration.upgrade()
    definition, valid = connection.execute(
        text(
            "SELECT pg_get_indexdef(indexrelid), indisvalid FROM pg_index "
            "WHERE indexrelid=to_regclass('ix_ontology_prop_values_text_exact_short')"
        )
    ).one()
    assert "value_text, entity_id, project_branch_id" in definition
    assert "octet_length(value_text) <= 512" in definition
    assert valid
    relationship_definition, relationship_valid = connection.execute(
        text(
            "SELECT pg_get_indexdef(indexrelid), indisvalid FROM pg_index "
            "WHERE indexrelid=to_regclass("
            "'ix_ontology_prop_values_relationship_text_exact_short')"
        )
    ).one()
    assert "value_text, relationship_id, project_branch_id" in relationship_definition
    assert "octet_length(value_text) <= 512" in relationship_definition
    assert relationship_valid


def test_branch_overlay_lookup_uses_target_property_index(property_index_connection):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.modules.ontology.property_values.scope import visible_property_clause

    connection, scope = property_index_connection
    connection.execute(text("UPDATE ontology_property_values SET project_branch_id=NULL"))
    target_index = next(
        i
        for i in OntologyPropertyValue.__table__.indexes
        if i.name == "ix_ontology_prop_values_entity_property"
    )
    connection.execute(CreateIndex(target_index))
    connection.execute(
        text("""INSERT INTO ontology_property_values
        SELECT gen_random_uuid(), project_id,tenant_id,:project_branch_id,
        entity_id,NULL,property_name,'overridden'
        FROM ontology_property_values WHERE value_text='value-42'"""),
        scope,
    )
    # A new index built after HOT updates is not planner-eligible until commit.
    connection.commit()
    connection.execute(text("ANALYZE ontology_property_values"))
    table = OntologyPropertyValue.__table__
    with selected_branch_scope(scope["project_branch_id"]):
        statement = select(table.c.entity_id).where(
            table.c.project_id == scope["project_id"],
            table.c.tenant_id == scope["tenant_id"],
            table.c.property_name == "key",
            table.c.entity_id.is_not(None),
            property_filters.text_property_match_clause(table.c.value_text, ["value-42"]),
            visible_property_clause(table.c, tenant_id=scope["tenant_id"]),
        )
        assert not connection.execute(statement).all()
        sql = str(
            statement.compile(dialect=connection.dialect, compile_kwargs={"literal_binds": True})
        )
        connection.execute(text("SET LOCAL enable_seqscan = off"))
        plan = connection.execute(text("EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + sql)).scalar_one()
        nodes = [plan[0]["Plan"]]
        index_names = []
        while nodes:
            node = nodes.pop()
            if node.get("Index Name"):
                index_names.append(node["Index Name"])
            nodes.extend(node.get("Plans", []))
        assert "ix_ontology_prop_values_text_exact_short" in index_names
        if "ix_ontology_prop_values_entity_property" not in index_names:
            import json

            definitions = (
                connection.execute(
                    text(
                        "SELECT indexdef FROM pg_indexes WHERE schemaname=current_schema() "
                        "AND tablename='ontology_property_values'"
                    )
                )
                .scalars()
                .all()
            )
            pytest.fail(json.dumps({"sql": sql, "plan": plan, "indexes": definitions}, indent=2))


def test_relationship_properties_use_their_own_branch_overlay(property_index_connection):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.modules.ontology.property_values.scope import visible_property_clause

    connection, scope = property_index_connection
    relationship = uuid.uuid4()
    for branch, value in [
        (None, "main"),
        (scope["project_branch_id"], "selected"),
        (uuid.uuid4(), "sibling"),
    ]:
        connection.execute(
            text("""INSERT INTO ontology_property_values VALUES (
            gen_random_uuid(), :project_id,:tenant_id,:branch,NULL,:relationship,'key',:value)"""),
            {**scope, "branch": branch, "relationship": relationship, "value": value},
        )
    columns = OntologyPropertyValue.__table__.c
    for branch, expected in [(None, "main"), (scope["project_branch_id"], "selected")]:
        with selected_branch_scope(branch):
            statement = select(columns.value_text).where(
                columns.relationship_id == relationship,
                visible_property_clause(
                    columns, target="relationship", tenant_id=scope["tenant_id"]
                ),
            )
            assert connection.execute(statement).scalars().all() == [expected]


@pytest.mark.parametrize("override_tenant", ["current", "legacy", "other"])
def test_legacy_main_values_are_overridden_only_by_visible_tenant(
    property_index_connection, override_tenant
):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.modules.ontology.property_values.scope import visible_property_clause

    connection, scope = property_index_connection
    connection.execute(
        text(
            "UPDATE ontology_property_values SET tenant_id=NULL,project_branch_id=NULL "
            "WHERE value_text='value-42'"
        )
    )
    tenant = {"current": scope["tenant_id"], "legacy": None, "other": uuid.uuid4()}[override_tenant]
    connection.execute(
        text("""INSERT INTO ontology_property_values
        SELECT gen_random_uuid(),project_id,:override_tenant,:project_branch_id,
        entity_id,NULL,property_name,'overridden'
        FROM ontology_property_values WHERE value_text='value-42'"""),
        {**scope, "override_tenant": tenant},
    )
    columns = OntologyPropertyValue.__table__.c
    with selected_branch_scope(scope["project_branch_id"]):
        statement = select(columns.value_text).where(
            columns.value_text == "value-42",
            visible_property_clause(columns, tenant_id=scope["tenant_id"]),
        )
        assert connection.execute(statement).scalars().all() == (
            ["value-42"] if override_tenant == "other" else []
        )
