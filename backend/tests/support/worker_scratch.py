"""Isolated owner session matching the system materialization worker."""

import os
from unittest.mock import patch

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.workers import access_context


@pytest.fixture
def db_session(owner_engine):
    connection = owner_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        if transaction.is_active:
            transaction.rollback()
        connection.close()


@pytest.fixture
def system_worker_access():
    """The explicit system scope ``run_tabular_materialization_actor`` runs under.

    A full materialization on the owner session needs it: steps that admit
    records on a governed connection skip admission only inside this scope,
    exactly as they do in the worker.
    """
    with (
        principal_scope(None),
        patch.object(access_context, "_worker_pid", os.getpid()),
        access_context.scheduler_access_scope(),
    ):
        yield
