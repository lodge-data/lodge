"""Two edits of one transform from the same observed version, on independent connections.

Production: an edit was still uncommitted (queued behind the project's write
lock) when a second edit, sent with the same ``if_match_version``, read the
transform. The second passed the version check against the old row and then
failed on ``ux_asset_unit_provenance_current_key`` with a 500, instead of
being refused as stale.
"""

from __future__ import annotations

import contextvars
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

import backend.api.transforms.core as transforms_core
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.transforms import Transform
from backend.models.transforms.schemas import TransformUpdate
from backend.tests.integration.tabular.test_materialization_preparation_progress_lock import (
    committed_project as committed_project,
)

pytestmark = pytest.mark.integration


def test_an_edit_racing_one_still_in_flight_is_refused_as_stale(
    engine, committed_project, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_session, project = committed_project
    owner = db_session.get(User, project.owner_id)
    assert owner is not None
    transform = Transform(
        project_id=project.id,
        display_name="race",
        kind="sql",
        source_code="SELECT 1",
        inputs=[],
        version=1,
    )
    db_session.add(transform)
    db_session.commit()
    transform_id = transform.id

    @contextmanager
    def independent_session() -> Iterator[Session]:
        with Session(engine) as session:
            yield session

    monkeypatch.setattr(transforms_core, "get_session", independent_session)
    user = AuthUser(
        user_id=str(owner.id),
        email=owner.email,
        display_name=owner.email,
        is_admin=False,
        principal_kind="user",
    )

    def second_edit() -> object:
        return transforms_core.update_transform(
            transform_id,
            TransformUpdate(source_code="SELECT 3"),
            if_match_version=1,
            user=user,
        )

    try:
        with Session(engine) as first_writer, ThreadPoolExecutor(max_workers=1) as pool:
            first_writer.execute(
                text("UPDATE transforms SET version = version + 1 WHERE id = :id"),
                {"id": transform_id},
            )
            second = pool.submit(contextvars.copy_context().run, second_edit)
            # The second edit waits at the row while the first is uncommitted.
            with pytest.raises(FutureTimeout):
                second.result(timeout=1.0)
            first_writer.commit()
            with pytest.raises(HTTPException) as refused:
                second.result(timeout=30)
        assert refused.value.status_code == 409
        assert "current=2" in str(refused.value.detail)
    finally:
        db_session.rollback()
        for table in ("asset_versions", "asset_unit_provenance"):
            db_session.execute(
                text(f"DELETE FROM {table} WHERE asset_id = :id"), {"id": transform_id}
            )
        db_session.execute(text("DELETE FROM transforms WHERE id = :id"), {"id": transform_id})
        db_session.commit()
