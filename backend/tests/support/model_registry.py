"""Register SQLModel models needed by backend tests."""

from __future__ import annotations

from backend.models.registry import register_models


def register_test_models() -> None:
    """Import model modules so SQLModel.metadata sees every test table."""
    register_models()
