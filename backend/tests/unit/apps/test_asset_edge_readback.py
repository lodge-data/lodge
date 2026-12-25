"""The idempotent edge read-back must stay indexable."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.models.access.users import User
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.tests.unit.apps.test_asset_edge import _datatable, _document, _project

pytestmark = pytest.mark.unit


def test_re_emit_read_back_is_indexable(db_session: Session, admin_user: User) -> None:
    """Every materialization re-emits its produces edge; the read must not scan."""

    tenant_id = uuid.uuid4()
    project = _project(db_session, admin_user, tenant_id)
    upstream = _document(db_session, project)
    downstream = _datatable(db_session, project)
    kwargs = dict(
        upstream_kind=AssetKind.DOCUMENT,
        upstream_id=upstream.id,
        downstream_kind=AssetKind.DATATABLE,
        downstream_id=downstream.id,
        edge_type="produces",
        tenant_id=tenant_id,
    )
    first = record_edge(db_session, **kwargs)
    statements: list[tuple[str, object]] = []

    def _capture(_conn, _cursor, statement, parameters, _context, _many) -> None:
        if statement.lstrip().upper().startswith("SELECT") and "FROM asset_edges" in statement:
            statements.append((statement, parameters))

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", _capture)
    try:
        again = record_edge(db_session, **kwargs)
    finally:
        event.remove(connection, "before_cursor_execute", _capture)

    assert again.id == first.id
    [(statement, _parameters)] = statements
    # ``IS NOT DISTINCT FROM`` cannot use a btree index, so the
    # read-back scanned the whole edge table on every re-emit.
    assert "IS NOT DISTINCT FROM" not in statement.upper()
    assert "asset_edges.project_branch_id IS NULL" in statement
    for column in ("tenant_id", "upstream_id", "downstream_id", "edge_type", "locator"):
        assert f"asset_edges.{column} = " in statement
