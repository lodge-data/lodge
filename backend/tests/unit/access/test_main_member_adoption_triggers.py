"""Generated adoption triggers keep one Main row per natural key (invariant I2).

Every labelled unique key of every layered table is exercised through the
generator: a Main insert on a key a member row holds takes the member's label
and conflicts with it, while branch inserts and inserts without a member are
untouched. Foreign keys to unrelated parents are not what these tests are
about, so the session runs with ``session_replication_role = replica`` and the
adoption triggers are enabled ALWAYS; CHECK and NOT NULL constraints still
apply.
"""

from __future__ import annotations

import importlib.util
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Column, Index, Integer, MetaData, Table, null, select, text
from sqlalchemy.dialects.postgresql import UUID, insert
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel

from backend.core.project_branches.merge_classes import LAYERED_TABLES, MERGE_IN_PLACE_TABLES
from backend.migrations.adoption_triggers import AdoptionKey, families, families_v2
from backend.migrations.generated_triggers import (
    drop_statements,
    group_by_table,
    install_statements,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.project_branches.adoption_triggers import (
    adoption_families,
    adoption_keys_for,
    adoption_trigger_drift,
    derived_adoption_keys,
    install_adoption_triggers,
    layered_adoption_keys,
)
from backend.tests.support.branch_row_helpers import generated_value, insert_row, row_values
from backend.tests.support.main_membership import join_main
from backend.tests.support.owner_privileges import schema_owner

_UPSERTED_AT = datetime(2001, 1, 1, tzinfo=timezone.utc)
_VERSIONS = Path(__file__).resolve().parents[3] / "migrations" / "versions"
# Values a CHECK constraint ties to the key a row uses.
_KEY_OVERRIDES: dict[str, dict[str, Any]] = {
    "ix_ontology_prop_values_entity_property": {"target_kind": "entity"},
    "ix_ontology_prop_values_relationship_property": {"target_kind": "relationship"},
    "uq_subject_assignment_target_value": {"target_kind": "entity"},
}


def _latest_migrated_keys() -> frozenset[AdoptionKey]:
    """The snapshot of the newest migration that installs the adoption triggers."""

    snapshots = []
    for path in sorted(_VERSIONS.glob("*.py")):
        if "ADOPTION_KEYS = " not in path.read_text():
            continue
        spec = importlib.util.spec_from_file_location(path.stem, path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        snapshots.append((module.revision, frozenset(module.ADOPTION_KEYS)))
    assert snapshots
    return max(snapshots)[1]


def test_newest_migration_installs_the_derived_keys() -> None:
    assert _latest_migrated_keys() == set(derived_adoption_keys()), (
        "A membership-visible table gained or lost a labelled unique key; add a "
        "migration with an updated ADOPTION_KEYS that installs the triggers for it."
    )


def test_installed_family_covers_every_layered_key() -> None:
    assert set(derived_adoption_keys()) == set(layered_adoption_keys())
    # The membership tables adopt every member; elsewhere only members with a
    # layer row are adopted (every merge writes one).
    for family in adoption_families(derived_adoption_keys()):
        ((_name, body),) = family.functions
        layered = "project_main_member_layers" in body
        assert layered == (family.table not in MERGE_IN_PLACE_TABLES), family.table


def test_every_probe_matches_the_label_by_equality() -> None:
    # ``label = ANY(ARRAY(...))`` let a custom plan filter the label instead of
    # seeking on it, so each insert walked every row of the key's leading
    # columns (every contribution in a project). Each probe must pin every
    # key column, the label included, with ``=`` or ``IS NULL``.
    keys_by_table = group_by_table(derived_adoption_keys())
    for family in adoption_families(derived_adoption_keys()):
        ((_name, body),) = family.functions
        assert "ANY(" not in body, family.table
        lookups = {
            line.strip() for line in body.splitlines() if line.lstrip().startswith("AND target.")
        }
        expected = {f"AND target.{key.label} = adopt_branch" for key in keys_by_table[family.table]}
        assert lookups and lookups <= expected, family.table


def test_every_layered_table_derives_its_declared_unique_keys() -> None:
    derived: dict[str, set[frozenset[str]]] = {}
    for key in layered_adoption_keys():
        derived.setdefault(key.table, set()).add(frozenset(key.columns))
    declared = {
        table: {frozenset(key) for key in spec.unique_keys}
        for table, spec in LAYERED_TABLES.items()
        if spec.unique_keys
    }
    assert derived == declared


def test_generated_keys_keep_the_0590_keys() -> None:
    keys = {(key.table, key.columns, key.present) for key in derived_adoption_keys()}
    assert {
        ("ontology_property_values", ("entity_id", "property_name"), ("entity_id",)),
        ("ontology_property_values", ("relationship_id", "property_name"), ("relationship_id",)),
        (
            "entity_timeseries_property_refs",
            ("entity_id", "property_name", "mapping_id", "identity_filter_key"),
            (),
        ),
        ("tabular_relationship_bundles", ("mapping_id", "row_key", "chunk_ordinal"), ()),
    } <= keys


def _scratch_table(predicate: str) -> Table:
    table = Table(
        "scratch_keys",
        MetaData(),
        Column("id", Integer, primary_key=True),
        Column("project_branch_id", UUID, nullable=True),
        Column("a", Integer, nullable=True),
        Column("b", Integer, nullable=True),
    )
    Index(
        "ux_scratch",
        table.c.a,
        table.c.b,
        table.c.project_branch_id,
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=text(predicate),
    )
    return table


def test_partial_keys_apply_only_when_present() -> None:
    (key,) = adoption_keys_for(_scratch_table("a IS NOT NULL"), "project_branch_id")
    assert (key.columns, key.present, key.nullable) == (("a", "b"), ("a",), ("b",))


def test_any_other_predicate_needs_a_manual_key() -> None:
    with pytest.raises(ValueError, match="MANUAL_ADOPTION_KEYS"):
        adoption_keys_for(_scratch_table("a > 0"), "project_branch_id")


def test_drift_compares_derived_keys_with_installed_triggers(db_session: Session) -> None:
    # The test schema has them installed, as production does; start without.
    with schema_owner(db_session):
        for statement in drop_statements(adoption_families(derived_adoption_keys())):
            db_session.execute(text(statement))
    drift = adoption_trigger_drift(db_session)
    assert drift and set(drift.values()) == {"missing"}

    with schema_owner(db_session):
        install_adoption_triggers(db_session)
    assert adoption_trigger_drift(db_session) == {}

    # A database still on version 2 (ANY-array lookups) needs every function replaced.
    with schema_owner(db_session):
        statements = install_statements(families_v2(layered_adoption_keys(), MERGE_IN_PLACE_TABLES))
        for statement in statements:
            db_session.execute(text(statement))
    drift = adoption_trigger_drift(db_session)
    generated = adoption_families(derived_adoption_keys())
    expected = {name for family in generated for name, _body in family.functions}
    assert drift == dict.fromkeys(expected, "differs")


@pytest.fixture
def world(db_session: Session, project: Project) -> dict[str, Any]:
    with schema_owner(db_session):
        install_adoption_triggers(db_session, layered_adoption_keys())
        db_session.execute(text("SET LOCAL session_replication_role = replica"))
        for family in families(layered_adoption_keys()):
            for trigger, _clause in family.triggers:
                db_session.execute(
                    text(f"ALTER TABLE {family.table} ENABLE ALWAYS TRIGGER {trigger}")
                )
    branches = {}
    for name in ("member", "other"):
        branches[name] = ProjectBranch(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            clock_at=datetime.now(timezone.utc),
            status="active",
        )
        db_session.add(branches[name])
    db_session.flush()
    return {"project": project, **branches}


def _readable_scope(table_name: str, project: Project) -> dict[str, Any]:
    """Key columns row security checks, set to what the fixture reader can read.

    Rows must belong to the test project, and an asset edge's endpoints must be
    assets the reader sees; both studio endpoints resolve to the project itself.
    """

    scope: dict[str, Any] = {"project_id": project.id, "tenant_id": project.tenant_id}
    if table_name == "asset_edges":
        scope.update(
            upstream_kind=AssetKind.ONTOLOGY_STUDIO.value,
            upstream_id=project.id,
            downstream_kind=AssetKind.MODEL_STUDIO.value,
            downstream_id=project.id,
        )
    return scope


def _key_values(key: AdoptionKey, project: Project, *, nulls: bool) -> dict[str, Any]:
    table = SQLModel.metadata.tables[key.table]
    scope = _readable_scope(key.table, project)
    values = {
        column: scope[column] if column in scope else generated_value(table.c[column])
        for column in key.columns
    }
    if nulls:
        # SQL NULL, not a JSON null.
        values.update(dict.fromkeys(key.nullable, null()))
    return {**values, **_KEY_OVERRIDES.get(key.name, {})}


def _owners(
    session: Session, key: AdoptionKey, values: dict[str, Any], **exact: Any
) -> list[uuid.UUID | None]:
    table = SQLModel.metadata.tables[key.table]
    labels = session.execute(
        select(table.c.project_branch_id).where(
            *(table.c[column].is_not_distinct_from(values[column]) for column in key.columns),
            *(table.c[column] == value for column, value in exact.items()),
        )
    ).scalars()
    return sorted(labels, key=str)


def _upserted(key: AdoptionKey) -> dict[str, Any]:
    """A non-key column an upsert sets, to observe which row it updated."""

    table = SQLModel.metadata.tables[key.table]
    if "updated_at" in table.c:
        return {"updated_at": _UPSERTED_AT}
    column = next(
        c.name for c in table.c if c.name not in key.columns and c.type.python_type is str
    )
    return {column: "upserted"}


def _upsert_main(
    session: Session, world: dict[str, Any], key: AdoptionKey, values: dict[str, Any]
) -> None:
    """Upsert a Main row on ``key``; an adopted row updates the holder's row in place."""

    statement = insert(SQLModel.metadata.tables[key.table]).values(
        **row_values(key.table, world["project"], None, **values)
    )
    predicate = " AND ".join(f"{column} IS NOT NULL" for column in key.present)
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[key.label, *key.columns],
            index_where=text(predicate) if predicate else None,
            set_=_upserted(key),
        )
    )


_CASES = [
    pytest.param(key, nulls, id=f"{key.name}{'-nulls' if nulls else ''}")
    for key in layered_adoption_keys()
    for nulls in ((False, True) if key.nullable else (False,))
]


@pytest.mark.parametrize(("key", "nulls"), _CASES)
def test_main_insert_adopts_the_member_row_of_every_key(
    db_session: Session, world: dict[str, Any], key: AdoptionKey, nulls: bool
) -> None:
    values = _key_values(key, world["project"], nulls=nulls)
    member = world["member"].id
    insert_row(db_session, key.table, world["project"], member, **values)
    join_main(db_session, world["project"], world["member"])

    statement = insert(SQLModel.metadata.tables[key.table]).values(
        **row_values(key.table, world["project"], None, **values)
    )
    # A plain Main insert on the member's key is a duplicate of a Main row.
    with pytest.raises(IntegrityError, match="duplicate key"):
        with db_session.begin_nested():
            db_session.execute(statement)
    # An upsert on the key updates the member row, which stays Main's.
    _upsert_main(db_session, world, key, values)
    assert _owners(db_session, key, values) == [member]
    assert _owners(db_session, key, values, **_upserted(key)) == [member]

    # Another branch keeps its own row.
    insert_row(db_session, key.table, world["project"], world["other"].id, **values)
    assert _owners(db_session, key, values) == sorted([member, world["other"].id], key=str)


# One key per generated shape: a layered table with nullable key columns, a
# membership table with ``present`` guards, and a namespaced two-key table.
_LATER_MEMBER_KEYS = [
    key
    for key in layered_adoption_keys()
    if key.name
    in {
        "uq_ontology_relationship_contribution_scope",
        "ix_ontology_prop_values_entity_property",
        "uq_tabular_relationship_bundle_source_row",
    }
]


@pytest.mark.parametrize("key", _LATER_MEMBER_KEYS, ids=lambda key: key.name)
def test_main_insert_adopts_the_row_of_a_later_member(
    db_session: Session, world: dict[str, Any], key: AdoptionKey
) -> None:
    # Members are probed in branch-id order; the holder is the last one, so
    # the probe of the first member must miss and the loop must go on.
    first, holder = sorted((world["member"], world["other"]), key=lambda branch: str(branch.id))
    values = _key_values(key, world["project"], nulls=False)
    insert_row(db_session, key.table, world["project"], holder.id, **values)
    join_main(db_session, world["project"], first)
    join_main(db_session, world["project"], holder)

    _upsert_main(db_session, world, key, values)
    assert _owners(db_session, key, values) == [holder.id]
    assert _owners(db_session, key, values, **_upserted(key)) == [holder.id]


@pytest.mark.parametrize("key", layered_adoption_keys(), ids=lambda key: key.name)
def test_without_a_member_main_inserts_are_untouched(
    db_session: Session, world: dict[str, Any], key: AdoptionKey
) -> None:
    values = _key_values(key, world["project"], nulls=False)
    member = world["member"].id
    insert_row(db_session, key.table, world["project"], member, **values)
    insert_row(db_session, key.table, world["project"], None, **values)
    assert _owners(db_session, key, values) == sorted([member, None], key=str)
