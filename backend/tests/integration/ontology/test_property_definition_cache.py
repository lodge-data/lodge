"""The property-definition lookup is narrow, cached, and never stale.

Each writer below commits in its own session, as a request in the other API
process would, so the data-version log moves exactly as it does in production.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.property_values import definitions as cache_module
from backend.modules.ontology.property_values.definitions import (
    PropertyDefinition,
    clear_property_definition_cache,
    property_definitions_for_project,
)
from backend.tests.support.main_membership import create_branch

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class Scope:
    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    owner_id: uuid.UUID


@pytest.fixture
def scope(engine: Engine) -> Iterator[Scope]:
    clear_property_definition_cache()
    with Session(engine) as session:
        owner = User(email=f"defs-{uuid.uuid4()}@test.local", display_name="Definitions")
        session.add(owner)
        session.flush()
        project = Project(name="Definitions", owner_id=owner.id)
        session.add(project)
        session.flush()
        ids = Scope(project.id, project.tenant_id, owner.id)
        session.commit()
    try:
        yield ids
    finally:
        clear_property_definition_cache()
        with Session(engine) as session:
            for statement in (
                "DELETE FROM ontology_property_definitions WHERE project_id = :p",
                "DELETE FROM project_branch_changes WHERE project_id = :p",
                "DELETE FROM project_branches WHERE project_id = :p",
                "DELETE FROM read_cache_changes WHERE project_id = :p",
                "DELETE FROM projects WHERE id = :p",
            ):
                session.execute(text(statement), {"p": ids.project_id})
            session.execute(text("DELETE FROM users WHERE id = :u"), {"u": ids.owner_id})
            session.commit()


def _define(
    engine: Engine, scope: Scope, name: str, value_type: str = "string", **extra: object
) -> uuid.UUID:
    with Session(engine) as session:
        row = OntologyPropertyDefinition(
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
            name=name,
            value_type=value_type,
            **extra,
        )
        session.add(row)
        session.commit()
        return row.id


def _lookup(engine: Engine, scope: Scope) -> dict[str, PropertyDefinition]:
    """One read in a fresh session, the way each request gets its own."""

    with Session(engine) as session:
        return property_definitions_for_project(
            session, tenant_id=scope.tenant_id, project_id=scope.project_id
        )


def _write(engine: Engine, statement: str, **params: object) -> None:
    with Session(engine) as session:
        session.execute(text(statement), params)
        session.commit()


class _Statements:
    """The SQL one block of code sends to the database."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.sql: list[str] = []

    def _record(self, _conn, _cursor, statement, *_rest) -> None:  # noqa: ANN001
        self.sql.append(statement)

    def __enter__(self) -> "_Statements":
        event.listen(self.engine, "before_cursor_execute", self._record)
        return self

    def __exit__(self, *_exc: object) -> None:
        event.remove(self.engine, "before_cursor_execute", self._record)

    def reading_definitions(self) -> int:
        return sum("FROM ontology_property_definitions" in sql for sql in self.sql)


# --- what is read ------------------------------------------------------------


def test_a_lookup_returns_immutable_values_and_builds_no_orm_rows(
    engine: Engine, scope: Scope
) -> None:
    _define(engine, scope, "state", "enum", enum_values=["WI", "MN"], value_aliases={"Wis": "WI"})

    with Session(engine) as session:
        found = property_definitions_for_project(
            session, tenant_id=scope.tenant_id, project_id=scope.project_id
        )

        assert len(session.identity_map) == 0
    definition = found["state"]
    assert isinstance(definition, PropertyDefinition)
    assert definition.value_type == "enum"
    assert definition.enum_values == ("WI", "MN")
    assert definition.value_aliases["Wis"] == "WI"
    with pytest.raises(TypeError):
        definition.value_aliases["x"] = "y"  # type: ignore[index]
    with pytest.raises(AttributeError):
        definition.value_type = "number"  # type: ignore[misc]


def test_deprecated_definitions_are_left_out(engine: Engine, scope: Scope) -> None:
    _define(engine, scope, "live")
    _define(engine, scope, "retired")
    _write(
        engine,
        "UPDATE ontology_property_definitions SET deprecated_at = now() WHERE name = 'retired'",
    )

    assert set(_lookup(engine, scope)) == {"live"}


def test_the_returned_dict_belongs_to_the_caller(engine: Engine, scope: Scope) -> None:
    _define(engine, scope, "height", "number")
    first = _lookup(engine, scope)
    first["intruder"] = first["height"]
    first.pop("height")

    assert set(_lookup(engine, scope)) == {"height"}


# --- the cache ---------------------------------------------------------------


def test_a_repeat_lookup_is_served_from_the_cache(engine: Engine, scope: Scope) -> None:
    _define(engine, scope, "height", "number")
    _lookup(engine, scope)

    with _Statements(engine) as statements:
        again = _lookup(engine, scope)

    assert again["height"].value_type == "number"
    assert statements.reading_definitions() == 0


def test_a_new_definition_is_visible_to_the_next_lookup(engine: Engine, scope: Scope) -> None:
    _define(engine, scope, "height", "number")
    assert set(_lookup(engine, scope)) == {"height"}

    _define(engine, scope, "weight", "number")

    assert set(_lookup(engine, scope)) == {"height", "weight"}


def test_an_updated_definition_is_visible_to_the_next_lookup(engine: Engine, scope: Scope) -> None:
    _define(engine, scope, "height", "string")
    assert _lookup(engine, scope)["height"].value_type == "string"

    _write(
        engine,
        "UPDATE ontology_property_definitions SET value_type = 'number' WHERE name = 'height'",
    )

    assert _lookup(engine, scope)["height"].value_type == "number"


def test_a_deleted_definition_is_gone_from_the_next_lookup(engine: Engine, scope: Scope) -> None:
    _define(engine, scope, "height", "number")
    _define(engine, scope, "weight", "number")
    assert set(_lookup(engine, scope)) == {"height", "weight"}

    _write(engine, "DELETE FROM ontology_property_definitions WHERE name = 'weight'")

    assert set(_lookup(engine, scope)) == {"height"}


def test_a_deprecated_definition_is_gone_from_the_next_lookup(engine: Engine, scope: Scope) -> None:
    _define(engine, scope, "height", "number")
    assert set(_lookup(engine, scope)) == {"height"}

    _write(engine, "UPDATE ontology_property_definitions SET deprecated_at = now()")

    assert _lookup(engine, scope) == {}


def test_a_write_by_another_session_reaches_a_reader_with_a_warm_cache(
    engine: Engine, scope: Scope
) -> None:
    """The other API process: its commit is the only signal this process gets."""
    _define(engine, scope, "height", "number")
    with Session(engine) as reader:
        before = property_definitions_for_project(
            reader, tenant_id=scope.tenant_id, project_id=scope.project_id
        )
        reader.commit()
        _define(engine, scope, "weight", "number")
        after = property_definitions_for_project(
            reader, tenant_id=scope.tenant_id, project_id=scope.project_id
        )

    assert set(before) == {"height"}
    assert set(after) == {"height", "weight"}


def test_a_transaction_sees_its_own_uncommitted_definitions_and_caches_none_of_them(
    engine: Engine, scope: Scope
) -> None:
    _define(engine, scope, "height", "number")
    _lookup(engine, scope)

    with Session(engine) as writer:
        writer.add(
            OntologyPropertyDefinition(
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
                name="draft",
                value_type="string",
            )
        )
        writer.flush()
        inside = property_definitions_for_project(
            writer, tenant_id=scope.tenant_id, project_id=scope.project_id
        )
        writer.rollback()

    assert set(inside) == {"height", "draft"}
    assert set(_lookup(engine, scope)) == {"height"}


def test_a_database_without_the_version_triggers_is_never_cached(
    engine: Engine, scope: Scope, monkeypatch: pytest.MonkeyPatch
) -> None:
    _define(engine, scope, "height", "number")
    monkeypatch.setattr(cache_module, "triggers_installed", lambda _session: False)

    _lookup(engine, scope)
    with _Statements(engine) as statements:
        _lookup(engine, scope)

    assert statements.reading_definitions() == 1


# --- isolation ---------------------------------------------------------------


def test_branch_scopes_do_not_share_definitions(engine: Engine, scope: Scope) -> None:
    _define(engine, scope, "shared", "string")
    with Session(engine) as session:
        branch_id = create_branch(
            session, Project(id=scope.project_id, tenant_id=scope.tenant_id), "Draft"
        ).id
        session.commit()
    with selected_branch_scope(branch_id):
        _define(engine, scope, "branch_only", "number")

    main_names = set(_lookup(engine, scope))
    with selected_branch_scope(branch_id):
        branch_names = set(_lookup(engine, scope))
    with selected_branch_scope(branch_id):
        branch_again = set(_lookup(engine, scope))
    main_again = set(_lookup(engine, scope))

    assert main_names == main_again == {"shared"}
    assert branch_names == branch_again == {"shared", "branch_only"}


def test_a_branch_write_reaches_a_warm_branch_cache(engine: Engine, scope: Scope) -> None:
    with Session(engine) as session:
        branch_id = create_branch(
            session, Project(id=scope.project_id, tenant_id=scope.tenant_id), "Draft"
        ).id
        session.commit()
    with selected_branch_scope(branch_id):
        assert _lookup(engine, scope) == {}
        _define(engine, scope, "branch_only", "number")

        assert set(_lookup(engine, scope)) == {"branch_only"}


def test_tenants_do_not_share_definitions(engine: Engine, scope: Scope) -> None:
    _define(engine, scope, "height", "number")
    with Session(engine) as session:
        other_tenant = uuid.uuid4()
        found = property_definitions_for_project(
            session, tenant_id=other_tenant, project_id=scope.project_id
        )

    assert found == {}
    assert set(_lookup(engine, scope)) == {"height"}


def test_the_callers_ambient_tenant_is_part_of_the_cache_key(engine: Engine, scope: Scope) -> None:
    """Row-level security shapes what a statement returns, so it shapes the key."""
    _define(engine, scope, "height", "number")
    keys_before = set(cache_module._cache)

    for ambient in ("", str(uuid.uuid4())):
        with Session(engine) as session:
            session.execute(text("SELECT set_config('lodge.tenant_id', :t, true)"), {"t": ambient})
            property_definitions_for_project(
                session, tenant_id=scope.tenant_id, project_id=scope.project_id
            )

    added = set(cache_module._cache) - keys_before
    assert len(added) == 2
    assert "" in {key[3] for key in added}
