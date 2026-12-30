import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import pytest

from backend.core.agent.supervised_reads import process_admission as admission


@pytest.fixture
def redis_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    directory = tempfile.TemporaryDirectory(prefix="lodge-redis-", dir="/tmp")
    socket = Path(directory.name) / "redis.sock"
    process = subprocess.Popen(
        [
            "redis-server",
            "--port",
            "0",
            "--unixsocket",
            str(socket),
            "--save",
            "",
            "--appendonly",
            "no",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            if socket.exists():
                break
            if process.poll() is not None:
                raise RuntimeError("test Redis exited during startup")
            time.sleep(0.01)
        assert socket.exists()
        url = f"unix://{socket}"
        monkeypatch.setattr(admission.settings, "redis_url", url)
        yield url
    finally:
        process.terminate()
        process.wait(timeout=5)
        directory.cleanup()


@pytest.fixture
def committed_workbook(owner_engine, request):
    from sqlalchemy import delete
    from sqlmodel import Session

    from backend.models.access.users import User
    from backend.models.projects.projects import Project
    from backend.models.tables.spreadsheets import SpreadsheetWorkspace
    from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

    user_id, project_id = uuid.uuid4(), uuid.uuid4()
    workspace_id = uuid.UUID(int=uuid.uuid4().int & ~0xFF)
    state = {"sheets": {}}
    if getattr(request, "param", None) == "oversized_response":
        state = {
            "sheets": {"s1": {"cellData": {"0": {"0": {"v": "é" * 1_500_000}}}}},
            "sheetOrder": ["s1"],
        }
    with Session(owner_engine) as session:
        session.add(
            User(
                id=user_id,
                tenant_id=DEFAULT_TEST_TENANT_ID,
                email=f"{user_id}@test.local",
                display_name="Reader",
            )
        )
        session.add(
            Project(
                id=project_id,
                tenant_id=DEFAULT_TEST_TENANT_ID,
                name="Reader project",
                owner_id=user_id,
            )
        )
        session.add(
            SpreadsheetWorkspace(
                id=workspace_id,
                tenant_id=DEFAULT_TEST_TENANT_ID,
                project_id=project_id,
                name="Reader workbook",
                state_json=state,
            )
        )
        session.commit()
    try:
        yield user_id, project_id, workspace_id, DEFAULT_TEST_TENANT_ID
    finally:
        with Session(owner_engine) as session:
            session.execute(
                delete(SpreadsheetWorkspace).where(SpreadsheetWorkspace.project_id == project_id)
            )
            session.execute(delete(Project).where(Project.id == project_id))
            session.execute(delete(User).where(User.id == user_id))
            session.commit()


@pytest.fixture(params=["from nothing", "from the loaded host"])
def reader_start(request, monkeypatch: pytest.MonkeyPatch):
    """Both ways a supervised read starts must behave the same."""
    from backend.core.agent.supervised_reads import process_host

    loaded = request.param == "from the loaded host"
    monkeypatch.setattr(admission.settings, "agent_reader_host", loaded)
    if loaded:
        process_host.stop()
        host = process_host._current_host()
        assert host is not None and host.wait_until_ready(90)
    yield request.param
    process_host.stop()
