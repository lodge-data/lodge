"""File finalization fixtures with the production worker's session semantics."""

import uuid
from contextlib import contextmanager
from functools import partial

import pytest
from sqlmodel import Session

from backend.core.runtime import run_lease
from backend.workers.documents import file_upload


@pytest.fixture
def worker(monkeypatch, session_factory, db_session):
    @contextmanager
    def production_session():
        try:
            with Session(
                bind=db_session.get_bind(), join_transaction_mode="create_savepoint"
            ) as session:
                yield session
        finally:
            # The HTTP fixture shares one identity map across requests.
            db_session.expire_all()

    monkeypatch.setattr(file_upload, "get_session", production_session)
    monkeypatch.setattr(file_upload, "progress_session", session_factory)
    monkeypatch.setattr(
        file_upload, "run_lease", partial(run_lease, session_factory=session_factory)
    )
    offers = []
    monkeypatch.setattr(file_upload.finalize_file_upload, "send", lambda *args: offers.append(args))
    return offers


def exhaust_retries(identifier, error_type):
    """Retry a recurring connection failure until the run's attempt cap fails it."""
    run_id = uuid.UUID(str(identifier))
    for _ in range(file_upload.KIND.max_attempts - 1):
        assert file_upload.execute_upload(run_id) is True
    with pytest.raises(error_type):
        file_upload.execute_upload(run_id)
