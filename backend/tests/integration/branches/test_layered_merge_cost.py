"""A layered merge writes in proportion to the edits, not to what the branch created.

Two branches differ only in how many entities they create (each with property
values and an identifier claim); both also copy and edit one Main entity. Every
INSERT, UPDATE and DELETE the merge runs is recorded with its row count: the
totals, and the flip's, must be equal for both sizes, and no created row may be
rewritten (its ``xmin`` must not move).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.identity_resolution_identity import (
    EntityIdentifierClaim,
    IdentityNamespace,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.project_branches import merge_layered
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    record_working_copy_change,
)
from backend.modules.project_branches.foreign_target_triggers import (
    install_foreign_target_triggers,
)
from backend.tests.support.layered_merge_fixture import _commit_everything, run_merge
from backend.tests.support.layered_merge_rows import LayeredMergeFixture, entity_row, value_row
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration

_DML = ("INSERT", "UPDATE", "DELETE", "WITH")


def _branch_with_created(
    session: Session, like: Project, created: int
) -> tuple[LayeredMergeFixture, set[uuid.UUID]]:
    """A branch creating ``created`` entities, and the ids of the one edit's rows."""

    project = Project(
        id=uuid.uuid4(), tenant_id=like.tenant_id, name=f"Cost {created}", owner_id=like.owner_id
    )
    session.add(project)
    session.commit()
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Cost branch",
        clock_at=datetime.now(timezone.utc),
    )
    fixture = LayeredMergeFixture(project, branch)
    namespace = fixture.add(
        session,
        "namespace",
        IdentityNamespace(
            tenant_id=project.tenant_id, name=f"cost_{created}", display_name="Cost namespace"
        ),
    )
    base = fixture.add(session, "base", entity_row(fixture, "base"))
    fixture.add(session, "base_status", value_row(fixture, "status", "main", entity=base))
    session.add(branch)
    session.commit()
    with selected_branch_scope(branch.id):
        edit = ensure_working_copy(session, base, resource_kind="entity", display_name="base")
        edit.properties = {"tier": "edited"}
        session.add(edit)
        record_working_copy_change(session, edit, resource_kind="entity", display_name="base")
        edited = fixture.add(
            session,
            "edited_status",
            value_row(fixture, "status", "edited", entity=edit, project_branch_id=branch.id),
        )
        edited_ids = {edit.id, edited.id}
        for index in range(created):
            entity = entity_row(fixture, f"created {index}", project_branch_id=branch.id)
            session.add(entity)
            session.flush()
            for name in ("a", "b", "c"):
                session.add(
                    value_row(fixture, name, str(index), entity=entity, project_branch_id=branch.id)
                )
            session.add(
                EntityIdentifierClaim(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    project_branch_id=branch.id,
                    entity_id=entity.id,
                    entity_type_name="player",
                    namespace_id=namespace.id,
                    namespace_name=namespace.name,
                    raw_value=f"C-{index}",
                    normalized_value=f"c-{index}",
                    confidence=1.0,
                )
            )
        session.flush()
        _commit_everything(session, branch)
        session.commit()
    return fixture, edited_ids


def _created_versions(
    session: Session, branch_id: uuid.UUID, edited: set[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """``xmin`` of every row the branch created: unchanged if never rewritten."""

    versions: dict[uuid.UUID, str] = {}
    for table in ("entities", "ontology_property_values", "entity_identifier_claims"):
        for row_id, xmin in session.execute(
            text(f"SELECT id, xmin::text FROM {table} WHERE project_branch_id = :branch"),
            {"branch": branch_id},
        ):
            if row_id not in edited:
                versions[row_id] = xmin
    return versions


@contextmanager
def _recorded(session: Session) -> Iterator[dict[str, Any]]:
    record: dict[str, Any] = {"rows": 0, "statements": 0, "flip_rows": 0, "flip_statements": 0}
    connection = session.connection()

    def after(_conn, cursor, statement, _parameters, _context, _many) -> None:  # noqa: ANN001
        if record.get("in_verification") or not statement.lstrip().upper().startswith(_DML):
            return
        rows = max(cursor.rowcount, 0)
        record["rows"] += rows
        record["statements"] += 1
        if record.get("in_flip"):
            record["flip_rows"] += rows
            record["flip_statements"] += 1

    event.listen(connection, "after_cursor_execute", after)
    try:
        yield record
    finally:
        event.remove(connection, "after_cursor_execute", after)


def _unrecorded(record: dict[str, Any], function: Any) -> Any:
    def call(*args: Any, **kwargs: Any) -> Any:
        record["in_verification"] = True
        try:
            return function(*args, **kwargs)
        finally:
            record["in_verification"] = False

    return call


def _merge_cost(
    session: Session, fixture: LayeredMergeFixture, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    flip = merge_layered.run_flip
    with _recorded(session) as record:

        def recorded_flip(*args: Any, **kwargs: Any) -> Any:
            record["in_flip"] = True
            try:
                return flip(*args, **kwargs)
            finally:
                record["in_flip"] = False

        monkeypatch.setattr(merge_layered, "run_flip", recorded_flip)
        # The post-merge verification only reads (in its own session in the
        # worker; here it shares the test connection), and its ``WITH`` reads
        # would count as writes.
        for name in ("capture_branch_snapshot", "verify_merge"):
            monkeypatch.setattr(
                merge_layered, name, _unrecorded(record, getattr(merge_layered, name))
            )
        run_merge(session, fixture)
    return record


def test_writes_do_not_grow_with_created_rows(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
    costs = {}
    for created in (20, 200):
        fixture, edited = _branch_with_created(db_session, project, created)
        before = _created_versions(db_session, fixture.branch.id, edited)
        assert len(before) == 5 * created
        costs[created] = _merge_cost(db_session, fixture, monkeypatch)
        # Created rows are Main by membership: none was written by the merge.
        assert _created_versions(db_session, fixture.branch.id, edited) == before
    small, large = costs[20], costs[200]
    print(f"layered merge writes: {costs}")
    assert small["rows"] == large["rows"]
    assert small["flip_rows"] == large["flip_rows"]
    assert small["statements"] == large["statements"]
    assert large["rows"] < 200
