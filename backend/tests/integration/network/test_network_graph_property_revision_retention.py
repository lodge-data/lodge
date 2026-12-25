"""A no-op projection run keeps its property revision unless a typed value changed.

These runs commit for real: the proof reads the read-cache data version, which
only committed writes move, and a transaction that has written a versioned table
proves nothing (``property_refresh``). The savepoint ``db_session`` would hold
every build inside the seeding transaction.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections import property_refresh
from backend.core.network.projections.binary.property_revision import property_revision
from backend.core.network.projections.materialization_closeout import (
    materialize_committed_network_graph_projection,
)
from backend.core.network.projections.property_refresh import PROPERTY_INPUTS_VERSION_KEY
from backend.models.access.users import User
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.projects.projects import Project
from backend.tests.integration.network.test_network_graph_color_refresh import _seed_colored_projection

pytestmark = pytest.mark.integration

_CLEANUP = (
    "DELETE FROM network_graph_projections WHERE project_id = :p",
    "DELETE FROM ontology_property_values WHERE project_id = :p",
    "DELETE FROM ontology_property_definitions WHERE project_id = :p",
    "DELETE FROM entity_type_definitions WHERE project_id = :p",
    "DELETE FROM entities WHERE project_id = :p",
    "DELETE FROM read_cache_changes WHERE project_id = :p",
    "DELETE FROM projects WHERE id = :p",
)


@pytest.fixture
def committed(engine, owner_engine) -> Iterator[SimpleNamespace]:  # noqa: ANN001
    with Session(owner_engine) as session:
        owner = User(email=f"revision-{uuid.uuid4()}@test.local", display_name="Revision")
        session.add(owner)
        session.flush()
        project = Project(name="Revision retention", owner_id=owner.id)
        session.add(project)
        session.flush()
        ids = SimpleNamespace(id=project.id, tenant_id=project.tenant_id, owner=owner.id)
        session.commit()
    try:
        with principal_scope(AccessPrincipal("user", str(ids.owner))), tenant_scope(ids.tenant_id):
            with Session(engine) as seeding:
                scope, entity, _projection, _signature = _seed_colored_projection(seeding, ids)
                entity_id = entity.id
            yield SimpleNamespace(project=ids, scope=scope, entity_id=entity_id, engine=engine)
    finally:
        with Session(owner_engine) as session:
            for statement in _CLEANUP:
                session.execute(text(statement), {"p": ids.id})
            session.execute(text("DELETE FROM users WHERE id = :u"), {"u": ids.owner})
            session.commit()


def _rebuild(graph: SimpleNamespace) -> tuple[str, dict]:
    with Session(graph.engine) as session:
        projection = materialize_committed_network_graph_projection(session, **graph.scope)
        session.commit()
        return property_revision(projection), dict(projection.metadata_json)


def _settled(graph: SimpleNamespace) -> str:
    # The seeded rows were never geo-placed, so the first run places them and
    # rotates; every later run with unchanged inputs is a true no-op.
    revision, metadata = _rebuild(graph)
    assert revision != "built"
    assert metadata[PROPERTY_INPUTS_VERSION_KEY] is not None
    return revision


def _write(graph: SimpleNamespace, statement: str) -> None:
    with Session(graph.engine) as writer:
        writer.execute(text(statement), {"entity": graph.entity_id, "project": graph.project.id})
        writer.commit()


def test_a_run_with_no_typed_change_keeps_the_revision(committed) -> None:  # noqa: ANN001
    revision = _settled(committed)
    assert _rebuild(committed)[0] == revision
    assert _rebuild(committed)[0] == revision


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE ontology_property_values SET value_number = 11, value_text = '11' "
        "WHERE entity_id = :entity",
        "DELETE FROM ontology_property_values WHERE entity_id = :entity",
        "UPDATE ontology_property_definitions SET value_type = 'string' "
        "WHERE project_id = :project AND name = 'score'",
    ],
    ids=["value_update", "value_delete", "definition_change"],
)
def test_any_typed_writer_rotates_without_declaring_it(committed, statement: str) -> None:  # noqa: ANN001
    revision = _settled(committed)
    _write(committed, statement)
    rotated, _metadata = _rebuild(committed)
    assert rotated != revision
    # The change is consumed: the next unchanged run keeps the new revision.
    assert _rebuild(committed)[0] == rotated


def test_an_orm_insert_rotates_the_revision(committed) -> None:  # noqa: ANN001
    revision = _settled(committed)
    with Session(committed.engine) as writer:
        writer.add(
            OntologyPropertyValue(
                **committed.scope,
                entity_id=committed.entity_id,
                target_kind="entity",
                property_name="rank",
                value_type="number",
                raw_text="3",
                value_text="3",
                value_number=3,
                parse_status="parsed",
            )
        )
        writer.commit()
    assert _rebuild(committed)[0] != revision


def test_a_writer_that_commits_after_a_build_read_is_still_seen(committed) -> None:  # noqa: ANN001
    """Commit order, not start order: a write in flight during a build is never lost."""
    revision = _settled(committed)
    with Session(committed.engine) as writer:
        writer.execute(
            text(
                "UPDATE ontology_property_values SET value_number = 12, value_text = '12' "
                "WHERE entity_id = :entity"
            ),
            {"entity": committed.entity_id},
        )
        writer.flush()
        # The build cannot see the uncommitted write: nothing to rotate yet.
        assert _rebuild(committed)[0] == revision
        writer.commit()
    assert _rebuild(committed)[0] != revision


def test_a_build_in_a_transaction_that_wrote_typed_values_rotates(committed) -> None:  # noqa: ANN001
    revision = _settled(committed)
    with Session(committed.engine) as session:
        session.execute(
            text(
                "UPDATE ontology_property_values SET value_number = 13, value_text = '13' "
                "WHERE entity_id = :entity"
            ),
            {"entity": committed.entity_id},
        )
        projection = materialize_committed_network_graph_projection(session, **committed.scope)
        rotated = property_revision(projection)
        session.commit()
    assert rotated != revision
    # The build saw its own write, so the committed revision covers it.
    assert _rebuild(committed)[0] == rotated


def test_another_projects_typed_write_keeps_the_revision(committed, owner_engine) -> None:  # noqa: ANN001
    revision = _settled(committed)
    other = uuid.uuid4()
    with Session(owner_engine) as session:
        session.execute(
            text("INSERT INTO read_cache_changes (project_id) VALUES (:p)"), {"p": other}
        )
        session.commit()
    try:
        assert _rebuild(committed)[0] == revision
    finally:
        with Session(owner_engine) as session:
            session.execute(
                text("DELETE FROM read_cache_changes WHERE project_id = :p"), {"p": other}
            )
            session.commit()


def test_a_projection_without_a_recorded_version_rotates_once(committed) -> None:  # noqa: ANN001
    revision = _settled(committed)
    with Session(committed.engine) as session:
        session.execute(
            text(
                "UPDATE network_graph_projections "
                "SET metadata_json = metadata_json - :key WHERE project_id = :project"
            ),
            {"key": PROPERTY_INPUTS_VERSION_KEY, "project": committed.project.id},
        )
        session.commit()
    # Built before versions were recorded: it cannot prove its colours current.
    first, metadata = _rebuild(committed)
    assert first != revision
    assert metadata[PROPERTY_INPUTS_VERSION_KEY] is not None
    assert _rebuild(committed)[0] == first


def test_missing_version_triggers_prove_nothing(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(property_refresh, "triggers_installed", lambda _session: False)

    class _Result:
        def one(self):
            return SimpleNamespace(top=7, changes=3)

    class _Session:
        def execute(self, *_args, **_kwargs):
            return _Result()

    assert (
        property_refresh.read_property_inputs_version(_Session(), project_id=uuid.uuid4()) is None
    )
    kept = property_refresh.next_property_revision(
        _Session(),
        project_id=uuid.uuid4(),
        previous_metadata={
            "property_value_refresh_revision": "r",
            PROPERTY_INPUTS_VERSION_KEY: None,
        },
        inputs_version=None,
        inputs_unchanged=True,
    )
    assert kept["property_value_refresh_revision"] != "r"
