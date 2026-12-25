"""A hosted app's playback URL is refused while an administrator views as someone.

A playback URL is redeemed under a live viewer session; a view-as request has
none, so the URL could never play. The guard refuses it before admitting the
file, and admits every other viewer exactly as the file's bytes are admitted.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.api.public_apps import documents


def test_viewing_as_someone_is_refused_before_admission(monkeypatch: pytest.MonkeyPatch) -> None:
    admitted: list[object] = []
    monkeypatch.setattr(documents, "public_file_content", lambda *args: admitted.append(args))
    app = SimpleNamespace(viewing=object())

    with pytest.raises(HTTPException) as refused:
        documents.public_file_playback(app, {"file_id": str(uuid.uuid4())}, uuid.uuid4())  # type: ignore[arg-type]

    assert refused.value.status_code == 403
    assert "viewing as someone" in str(refused.value.detail)
    assert admitted == []


def test_other_viewers_get_the_file_admission(monkeypatch: pytest.MonkeyPatch) -> None:
    admitted: list[tuple[object, ...]] = []
    monkeypatch.setattr(documents, "public_file_content", lambda *args: admitted.append(args))
    app = SimpleNamespace(viewing=None)
    call = {"file_id": str(uuid.uuid4())}
    project = uuid.uuid4()

    documents.public_file_playback(app, call, project)  # type: ignore[arg-type]

    assert admitted == [(app, call, project)]
