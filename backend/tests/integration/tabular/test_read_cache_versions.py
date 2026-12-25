"""Every write to an input of a cached read moves the project's data version."""

from __future__ import annotations

import io
import re
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.io.postgres_copy import copy_buffer_into
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.migrations import read_version_triggers as family
from backend.models.access.users import User
from backend.models.assets.avatars import AssetAvatar
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.identity_resolution_graph import EntityGraphRevision
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.property_values.service import sync_entity_property_values
from backend.modules.ontology.read_cache.change_log import compact_change_log
from backend.modules.ontology.read_cache.fence import ReadFence, read_fence
from backend.modules.ontology.read_cache.versioned_inputs import (
    VERSIONED_TABLES,
    installed_trigger_count,
)
from backend.tests.api.ontology.test_ontology_entity_query import _seed_players
from backend.tests.support.main_membership import create_branch, join_main
from backend.tests.support.guest_access import define_dimension, restrict_entity
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration

#: Both families: the entity inputs (0644) and the relationship inputs (0646).
ALL_VERSIONED = VERSIONED_TABLES + family.RELATIONSHIP_VERSIONED_TABLES


def _fence(session: Session, project: Project, entity_type: str | None = None) -> ReadFence:
    return read_fence(session, project_id=project.id, entity_type=entity_type)


def _version(session: Session, project: Project) -> str:
    return _fence(session, project).data_version


def _log_rows(session: Session, project_id: uuid.UUID) -> int:
    return int(
        session.execute(
            text("SELECT count(*) FROM read_cache_changes WHERE project_id = :p"),
            {"p": project_id},
        ).scalar_one()
    )


def _clear_log(session: Session, project_id: uuid.UUID) -> None:
    session.execute(text("DELETE FROM read_cache_changes WHERE project_id = :p"), {"p": project_id})


def _moves_the_version(session: Session, project: Project, write: Callable[[], Any]) -> bool:
    """Whether ``write`` leaves the project's version different from before it.

    The shared test transaction coalesces every statement into one log row, so
    the log is emptied first: a statement whose trigger does not fire then leaves
    the version at its empty value.
    """
    _clear_log(session, project.id)
    before = _version(session, project)
    write()
    return _version(session, project) != before


# --- what is installed -------------------------------------------------------


def test_every_versioned_table_carries_the_four_triggers_in_force(db_session: Session) -> None:
    rows = db_session.execute(
        text(
            """
            SELECT cls.relname, trg.tgname, trg.tgenabled, proc.proname
            FROM pg_trigger trg
            JOIN pg_class cls ON cls.oid = trg.tgrelid
            JOIN pg_proc proc ON proc.oid = trg.tgfoid
            WHERE trg.tgname LIKE 'trg\\_lodge\\_rcv\\_%'
              AND cls.relname = ANY(:active_tables)
            """
        ),
        {"active_tables": [spec.table for spec in (*ALL_VERSIONED, *family.POINTER_TABLES)]},
    ).all()

    installed = {(row.relname, row.tgname): (row.tgenabled, row.proname) for row in rows}
    expected = {}
    for spec in ALL_VERSIONED:
        for name in family.trigger_names():
            function = (
                family.TRUNCATE_FUNCTION
                if name.endswith("truncate")
                else family.function_name(spec.table)
            )
            expected[(spec.table, name)] = ("O", function)
    for pointer in family.POINTER_TABLES:
        expected[(pointer.table, family.pointer_trigger_name())] = (
            "O",
            family.pointer_function_name(pointer.table),
        )
    assert installed == expected
    assert len(installed) == (
        installed_trigger_count() + installed_trigger_count(relationships=True)
    )


def test_installed_trigger_functions_are_the_frozen_ddl(db_session: Session) -> None:
    for spec in ALL_VERSIONED:
        statement = next(
            item
            for item in family.install_statements((spec,))
            if item.lstrip().startswith(
                f"CREATE OR REPLACE FUNCTION {family.function_name(spec.table)}()"
            )
        )
        expected = re.search(r"\$\$(.*)\$\$", statement, re.S)
        assert expected is not None
        installed = db_session.execute(
            text("SELECT prosrc FROM pg_proc WHERE proname = :name"),
            {"name": family.function_name(spec.table)},
        ).scalar_one()
        assert installed == expected.group(1), spec.table
    for pointer in family.POINTER_TABLES:
        statement = next(
            item
            for item in family.install_statements((), (pointer,))
            if item.lstrip().startswith(
                f"CREATE OR REPLACE FUNCTION {family.pointer_function_name(pointer.table)}()"
            )
        )
        expected = re.search(r"\$\$(.*)\$\$", statement, re.S)
        assert expected is not None
        installed = db_session.execute(
            text("SELECT prosrc FROM pg_proc WHERE proname = :name"),
            {"name": family.pointer_function_name(pointer.table)},
        ).scalar_one()
        assert installed == expected.group(1), pointer.table


@pytest.mark.parametrize("spec", ALL_VERSIONED, ids=lambda spec: spec.table)
def test_every_branch_of_every_trigger_function_runs_against_its_real_table(
    db_session: Session, spec: family.VersionedTable
) -> None:
    """A function naming a column its table lacks fails only when it first runs.

    Each statement below matches no row, so each trigger fires with empty
    transition tables and runs the SQL of its branch.
    """
    key = db_session.execute(
        text(
            "SELECT a.attname FROM pg_index i JOIN pg_attribute a "
            "ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey) "
            "WHERE i.indrelid = CAST(:table AS regclass) AND i.indisprimary LIMIT 1"
        ),
        {"table": spec.table},
    ).scalar_one()

    db_session.execute(text(f"INSERT INTO {spec.table} SELECT * FROM {spec.table} WHERE false"))
    db_session.execute(text(f"UPDATE {spec.table} SET {key} = {key} WHERE false"))
    db_session.execute(text(f"DELETE FROM {spec.table} WHERE false"))


# --- the trigger template, once per scope shape, for every kind of statement --


SHAPES = {
    "direct": ("rcv_direct", family.DIRECT),
    "revision": ("rcv_revision", family.VIA_REVISION),
    "all_projects": ("rcv_all_projects", family.ALL_PROJECTS),
    "direct_or_tenant": ("rcv_direct_or_tenant", family.DIRECT_OR_TENANT),
}


@pytest.fixture
def scratch_tables(db_session: Session) -> dict[str, str]:
    """One table per scope shape, carrying the family exactly as a real table does."""

    with schema_owner(db_session.connection()):
        for table, _ in SHAPES.values():
            db_session.execute(
                text(
                    f"CREATE TABLE {table} (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
                    "project_id uuid, tenant_id uuid, revision_id uuid, note text)"
                )
            )
            db_session.execute(text(f"GRANT ALL ON {table} TO PUBLIC"))
        for statement in family.install_statements(
            tuple(family.VersionedTable(table, query) for table, query in SHAPES.values()),
            (),
        ):
            db_session.execute(text(statement))
    return {name: table for name, (table, _) in SHAPES.items()}


def _scratch_row(shape: str, project: Project, session: Session) -> dict[str, Any]:
    revision = EntityGraphRevision(
        project_id=project.id, tenant_id=project.tenant_id, revision_number=1
    )
    session.add(revision)
    session.flush()
    return {
        "direct": {"project_id": project.id, "tenant_id": project.tenant_id},
        "revision": {"revision_id": revision.id, "tenant_id": project.tenant_id},
        "all_projects": {"tenant_id": project.tenant_id},
        "direct_or_tenant": {"project_id": project.id, "tenant_id": project.tenant_id},
    }[shape]


def _insert(table: str, row: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    columns = ", ".join(["id", *row])
    values = ", ".join(f":{key}" for key in ["id", *row])
    return text(f"INSERT INTO {table} ({columns}) VALUES ({values})"), {"id": uuid.uuid4(), **row}


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_each_kind_of_statement_moves_the_version(
    db_session: Session, project: Project, scratch_tables: dict[str, str], shape: str
) -> None:
    table = scratch_tables[shape]
    row = _scratch_row(shape, project, db_session)
    statement, params = _insert(table, row)
    columns = ["id", *row]

    def upsert() -> None:
        db_session.execute(
            text(
                f"INSERT INTO {table} ({', '.join(columns)}) VALUES "
                f"({', '.join(f':{c}' for c in columns)}) "
                "ON CONFLICT (id) DO UPDATE SET note = 'upserted'"
            ),
            params,
        )

    def copy() -> None:
        buffer = io.StringIO()
        values = {**row, "id": uuid.uuid4()}
        buffer.write("\t".join(str(values[c]) for c in columns) + "\n")
        buffer.seek(0)
        cursor = db_session.connection().connection.cursor()
        copy_buffer_into(cursor, table_sql=table, column_sql=", ".join(columns), buffer=buffer)

    writes: dict[str, Callable[[], Any]] = {
        "insert": lambda: db_session.execute(statement, params),
        "update": lambda: db_session.execute(text(f"UPDATE {table} SET note = 'changed'")),
        "upsert": upsert,
        "copy": copy,
        "delete": lambda: db_session.execute(text(f"DELETE FROM {table}")),
    }
    # Order matters: update and delete need the inserted row to exist.
    for kind in ("insert", "update", "upsert", "copy", "delete"):
        assert _moves_the_version(db_session, project, writes[kind]), (shape, kind)

    db_session.execute(statement, params)
    assert _moves_the_version(
        db_session, project, lambda: db_session.execute(text(f"TRUNCATE {table}"))
    ), (shape, "truncate")


def test_a_row_naming_only_its_tenant_moves_every_project_of_the_tenant(
    db_session: Session, project: Project, scratch_tables: dict[str, str]
) -> None:
    """An avatar of a kind that is not project scoped carries a tenant and no project."""
    statement, params = _insert(
        scratch_tables["direct_or_tenant"], {"tenant_id": project.tenant_id}
    )

    assert _moves_the_version(db_session, project, lambda: db_session.execute(statement, params))


def test_a_statement_that_changes_no_row_moves_nothing(
    db_session: Session, project: Project, scratch_tables: dict[str, str]
) -> None:
    table = scratch_tables["direct"]

    assert not _moves_the_version(
        db_session, project, lambda: db_session.execute(text(f"DELETE FROM {table} WHERE false"))
    )


def test_a_change_to_another_project_does_not_move_this_projects_version(
    db_session: Session, project: Project, admin_user: User, scratch_tables: dict[str, str]
) -> None:
    other = Project(
        id=uuid.uuid4(), tenant_id=project.tenant_id, name="Other", owner_id=admin_user.id
    )
    db_session.add(other)
    db_session.flush()
    statement, params = _insert(
        scratch_tables["direct"], {"project_id": other.id, "tenant_id": other.tenant_id}
    )

    assert not _moves_the_version(
        db_session, project, lambda: db_session.execute(statement, params)
    )


def test_a_change_that_can_reach_any_project_moves_every_projects_version(
    db_session: Session,
    project: Project,
    admin_user: User,
    provisioned_tenant,
    scratch_tables: dict[str, str],
) -> None:
    """Marking assignments are not filtered by tenant by the gates, so neither is the bump."""
    elsewhere = Project(
        id=uuid.uuid4(), tenant_id=provisioned_tenant.id, name="Elsewhere", owner_id=admin_user.id
    )
    db_session.add(elsewhere)
    db_session.flush()
    statement, params = _insert(scratch_tables["all_projects"], {"tenant_id": project.tenant_id})

    assert _moves_the_version(db_session, project, lambda: db_session.execute(statement, params))
    assert _version(db_session, elsewhere) != "0.0"


# --- real writers of the tables a read depends on ----------------------------


def test_entity_writers_move_the_version(db_session: Session, project: Project) -> None:
    players = _seed_players(db_session, project)
    ada = players["Ada"]

    def create() -> None:
        db_session.add(
            Entity(
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_type="player",
                canonical_name="New",
                aliases=["New"],
                properties={},
                mention_count=1,
                context_summary="",
            )
        )
        db_session.flush()

    def rename() -> None:
        ada.canonical_name = "Ada B"
        db_session.add(ada)
        db_session.flush()

    def change_property() -> None:
        ada.properties = {**ada.properties, "rating": 0.2}
        db_session.add(ada)
        db_session.flush()

    def archive() -> None:
        db_session.execute(
            text("UPDATE entities SET archived_at = now() WHERE id = :id"), {"id": ada.id}
        )

    def hard_delete() -> None:
        db_session.execute(text("DELETE FROM entities WHERE id = :id"), {"id": players["Bea"].id})

    def bulk_upsert() -> None:
        db_session.execute(
            text(
                "INSERT INTO entities (id, project_id, tenant_id, entity_type, canonical_name, "
                "mention_count, created_at, updated_at) "
                "VALUES (:id, :p, :t, 'player', 'Bulk', 1, now(), now()) "
                "ON CONFLICT (id) DO UPDATE SET canonical_name = 'Bulk again'"
            ),
            {"id": uuid.uuid4(), "p": project.id, "t": project.tenant_id},
        )

    for name, write in {
        "create": create,
        "rename": rename,
        "change a property": change_property,
        "archive": archive,
        "hard delete": hard_delete,
        "upsert": bulk_upsert,
    }.items():
        assert _moves_the_version(db_session, project, write), name


def test_property_value_and_definition_writers_move_the_version(
    db_session: Session, project: Project
) -> None:
    players = _seed_players(db_session, project)

    def resync() -> None:
        sync_entity_property_values(db_session, players["Cal"])
        db_session.execute(
            text("UPDATE ontology_property_values SET raw_text = 'x' WHERE entity_id = :id"),
            {"id": players["Cal"].id},
        )

    def define() -> None:
        db_session.add(
            OntologyPropertyDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="height",
                value_type="number",
            )
        )
        db_session.flush()

    assert _moves_the_version(db_session, project, resync)
    assert _moves_the_version(db_session, project, define)


def test_display_name_avatar_and_profile_writers_move_the_version(
    db_session: Session, project: Project
) -> None:
    ada = _seed_players(db_session, project)["Ada"]

    def avatar() -> None:
        db_session.add(
            AssetAvatar(
                tenant_id=project.tenant_id,
                project_id=project.id,
                asset_kind="entity",
                asset_id=ada.id,
                object_key="avatars/ada.png",
                content_type="image/png",
                source="upload",
            )
        )
        db_session.flush()

    def profile() -> None:
        db_session.add(
            EntityProfile(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=ada.id,
                display_name="Ada Lovelace",
                source_fingerprint="f" * 64,
            )
        )
        db_session.flush()

    assert _moves_the_version(db_session, project, avatar)
    assert _moves_the_version(db_session, project, profile)


def test_classification_moves_the_project_version(db_session: Session, project: Project) -> None:
    ada = _seed_players(db_session, project)["Ada"]
    identifier = ada.id
    keys = define_dimension(db_session, project, "versioned", ["staff"])
    assert _moves_the_version(
        db_session, project, lambda: restrict_entity(db_session, keys, identifier, "staff")
    )
    assert "record_access" in _fence(db_session, project).dependent


def test_joining_main_by_membership_moves_the_version(
    db_session: Session, project: Project
) -> None:
    _seed_players(db_session, project)
    branch = create_branch(db_session, project, "Member")

    assert _moves_the_version(db_session, project, lambda: join_main(db_session, project, branch))


def test_active_revision_writers_move_the_version(db_session: Session, project: Project) -> None:
    def create_revision() -> None:
        db_session.add(
            EntityGraphRevision(
                project_id=project.id, tenant_id=project.tenant_id, revision_number=1
            )
        )
        db_session.flush()

    def activate() -> None:
        db_session.execute(
            text("UPDATE entity_graph_revisions SET status = 'active' WHERE project_id = :p"),
            {"p": project.id},
        )

    assert _moves_the_version(db_session, project, create_revision)
    assert _moves_the_version(db_session, project, activate)


def _repairable_pointer(db_session: Session, project: Project) -> uuid.UUID:
    """An active revision the project's pointer does not name, so the repair path adopts it."""
    revision = EntityGraphRevision(
        project_id=project.id, tenant_id=project.tenant_id, revision_number=1, status="active"
    )
    db_session.add(revision)
    db_session.flush()
    db_session.execute(
        text("UPDATE projects SET active_entity_graph_revision_id = :stale WHERE id = :p"),
        {"stale": uuid.uuid4(), "p": project.id},
    )
    db_session.expire_all()
    return revision.id


def test_repairing_the_active_revision_pointer_moves_the_version(
    db_session: Session, project: Project
) -> None:
    from backend.modules.ontology.identity_resolution.revisions.revisions_lifecycle_ops import (
        ensure_baseline_entity_graph_revision,
    )

    revision_id = _repairable_pointer(db_session, project)

    def repair() -> None:
        ensure_baseline_entity_graph_revision(
            db_session, tenant_id=project.tenant_id, project_id=project.id
        )

    assert _moves_the_version(db_session, project, repair)
    db_session.expire_all()
    assert db_session.get(Project, project.id).active_entity_graph_revision_id == revision_id


def test_only_a_change_of_the_pointer_moves_the_version(
    db_session: Session, project: Project
) -> None:
    pointer = uuid.uuid4()
    assert _moves_the_version(
        db_session,
        project,
        lambda: db_session.execute(
            text("UPDATE projects SET active_entity_graph_revision_id = :v WHERE id = :p"),
            {"v": pointer, "p": project.id},
        ),
    )
    assert not _moves_the_version(
        db_session,
        project,
        lambda: db_session.execute(
            text(
                "UPDATE projects SET active_entity_graph_revision_id = :v, name = name "
                "WHERE id = :p"
            ),
            {"v": pointer, "p": project.id},
        ),
    )
    assert not _moves_the_version(
        db_session,
        project,
        lambda: db_session.execute(
            text("UPDATE projects SET name = name || '' WHERE id = :p"), {"p": project.id}
        ),
    )


def test_a_branch_pointer_change_moves_its_projects_version(
    db_session: Session, project: Project
) -> None:
    branch = create_branch(db_session, project, "Draft")
    assert _moves_the_version(
        db_session,
        project,
        lambda: db_session.execute(
            text("UPDATE project_branches SET active_entity_graph_revision_id = :v WHERE id = :b"),
            {"v": uuid.uuid4(), "b": branch.id},
        ),
    )


def test_truncate_of_a_versioned_table_moves_every_projects_version(
    db_session: Session, project: Project
) -> None:
    _seed_players(db_session, project)
    db_session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))

    def truncate() -> None:
        with schema_owner(db_session.connection()):
            db_session.execute(text("TRUNCATE entity_search_terms"))

    assert _moves_the_version(db_session, project, truncate)


# --- independent transactions ------------------------------------------------


@pytest.fixture
def committed_project(engine, owner_engine) -> Iterator[tuple[uuid.UUID, uuid.UUID | None]]:  # noqa: ANN001
    with Session(owner_engine) as session:
        owner = User(email=f"rcv-{uuid.uuid4()}@test.local", display_name="Version")
        session.add(owner)
        session.flush()
        project = Project(name="Version race", owner_id=owner.id)
        session.add(project)
        session.flush()
        ids = (project.id, project.tenant_id, owner.id)
        session.commit()
    try:
        with principal_scope(AccessPrincipal("user", str(ids[2]))), tenant_scope(ids[1]):
            yield ids[0], ids[1]
    finally:
        with Session(owner_engine) as session:
            for statement in (
                "DELETE FROM entities WHERE project_id = :p",
                "DELETE FROM read_cache_changes WHERE project_id = :p",
                "DELETE FROM projects WHERE id = :p",
            ):
                session.execute(text(statement), {"p": ids[0]})
            session.execute(text("DELETE FROM users WHERE id = :u"), {"u": ids[2]})
            session.commit()


def _committed_version(engine, project_id: uuid.UUID, tenant_id: uuid.UUID | None) -> str:  # noqa: ANN001
    with Session(engine) as reader:
        return read_fence(reader, project_id=project_id, entity_type=None).data_version


def _entity(project_id: uuid.UUID, tenant_id: uuid.UUID | None, name: str) -> Entity:
    return Entity(
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type="player",
        canonical_name=name,
        context_summary="",
    )


def test_a_writer_that_took_the_lower_id_and_commits_last_is_not_lost(
    engine,
    committed_project,  # noqa: ANN001
) -> None:
    """Identity values are taken when a statement runs, not when it commits.

    ``max(id)`` alone would not move when the earlier id commits; the row count
    does. The reader below caches nothing, it only compares what a cache would
    have been keyed on before and after.
    """
    project_id, tenant_id = committed_project
    slow = Session(engine)
    fast = Session(engine)
    try:
        slow.add(_entity(project_id, tenant_id, "Slow"))
        slow.flush()  # takes the lower id, uncommitted
        fast.add(_entity(project_id, tenant_id, "Fast"))
        fast.commit()  # takes the higher id and commits first
        while_slow_is_open = _committed_version(engine, project_id, tenant_id)

        slow.commit()
        after = _committed_version(engine, project_id, tenant_id)
    finally:
        slow.close()
        fast.close()

    top_before, _ = while_slow_is_open.split(".")
    top_after, _ = after.split(".")
    assert top_before == top_after
    assert while_slow_is_open != after


def test_an_uncommitted_write_is_invisible_to_the_version_until_it_commits(
    engine,
    committed_project,  # noqa: ANN001
) -> None:
    project_id, tenant_id = committed_project
    before = _committed_version(engine, project_id, tenant_id)
    writer = Session(engine)
    try:
        writer.add(_entity(project_id, tenant_id, "Pending"))
        writer.flush()
        assert _committed_version(engine, project_id, tenant_id) == before
        writer.rollback()
        assert _committed_version(engine, project_id, tenant_id) == before
    finally:
        writer.close()


def test_compaction_keeps_the_log_short_and_never_repeats_a_version(
    engine,
    committed_project,  # noqa: ANN001
) -> None:
    project_id, tenant_id = committed_project
    seen = [_committed_version(engine, project_id, tenant_id)]
    for number in range(6):
        with Session(engine) as session:
            session.add(_entity(project_id, tenant_id, f"Row {number}"))
            session.commit()
        seen.append(_committed_version(engine, project_id, tenant_id))
    assert len(set(seen)) == len(seen)

    with Session(engine) as session:
        compacted = compact_change_log(session, threshold=3)
        rows = _log_rows(session, project_id)
    seen.append(_committed_version(engine, project_id, tenant_id))

    assert compacted >= 1
    assert rows == 1
    assert len(set(seen)) == len(seen)

    with Session(engine) as session:
        session.add(_entity(project_id, tenant_id, "After"))
        session.commit()
    seen.append(_committed_version(engine, project_id, tenant_id))
    assert len(set(seen)) == len(seen)
