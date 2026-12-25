"""An enabled Iceberg engine whose warehouse lives under the test's ``tmp_path``.

Import ``warehouse`` into a test module to use it. The catalog serves as the
runtime role on the test database (``settings.database_url`` is pinned by the
session ``engine`` fixture), so tenant row security applies to it as it does
in a deployment.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlmodel import Session

import backend.core.tables.iceberg as iceberg_pkg
from backend.config import settings


@pytest.fixture
def warehouse(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Path]:
    """The local object root; the warehouse is its ``iceberg`` prefix."""

    root = tmp_path / "objects"
    cfg = settings.model_copy(
        update={
            "iceberg_enabled": True,
            "object_storage_backend": "local",
            "object_storage_local_root": str(root),
        }
    )
    catalog = iceberg_pkg.get_catalog(cfg)
    monkeypatch.setattr(iceberg_pkg, "get_catalog", lambda *_args, **_kwargs: catalog)
    monkeypatch.setattr(settings, "iceberg_enabled", True)
    yield root
    catalog.engine.dispose()


__all__ = ["warehouse"]
