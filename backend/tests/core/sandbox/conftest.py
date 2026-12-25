"""Shared fixtures for the sandbox test suite."""

import pathlib
import shutil
import tempfile

import pytest


@pytest.fixture
def sock_dir():
    """A short directory: AF_UNIX paths are capped near 104 bytes and
    pytest's tmp_path is routinely longer than that."""
    path = tempfile.mkdtemp(prefix="lg")
    try:
        yield pathlib.Path(path)
    finally:
        shutil.rmtree(path, ignore_errors=True)
