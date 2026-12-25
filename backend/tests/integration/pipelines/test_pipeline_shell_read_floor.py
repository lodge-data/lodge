"""A real sandbox command cannot return saved input bytes after mid-command revocation."""

import asyncio
import functools
import shutil
import tempfile
import threading
import uuid
from pathlib import Path

import pytest

from backend.core.agent.authorized_tools import shell_authorized
from backend.core.agent.contracts import AgentInvocationContext, Tool
from backend.core.agent.shell_runtime import session as shell_session
from backend.core.agent.shell_runtime.tool import AgentShellTool
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.sandbox.os_launch import RUNNER_JOBS_DIR_ENV, RUNNER_SOCKET_ENV
from backend.core.sandbox.runner_service import SandboxRunnerHandler, SandboxRunnerServer
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.tests.integration.agent.test_pipeline_agent_sql_floors import _agent
from backend.tests.integration.pipelines.test_pipeline_artifact_floors import _declassify
from backend.tests.support.isolated_reader_fixtures import db_session as db_session
from backend.tests.support.isolated_reader_fixtures import engine as engine
from backend.tests.support.isolated_reader_fixtures import owner_engine as owner_engine
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)
from backend.tests.support.isolated_reader_fixtures import reader_redis as reader_redis

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("reader_redis")]


def test_real_shell_rechecks_retained_read_floor_before_returning_stdout(
    db_session, project, admin_user, session_factory, monkeypatch, tmp_path
):
    root = Path(tempfile.mkdtemp(prefix="lps", dir="/tmp"))
    jobs = root / "jobs"
    jobs.mkdir()
    socket = root / "runner.sock"
    monkeypatch.setenv(RUNNER_SOCKET_ENV, str(socket))
    monkeypatch.setenv(RUNNER_JOBS_DIR_ENV, str(jobs))
    workdir = tmp_path / "work"
    workdir.mkdir()
    monkeypatch.setattr(shell_session, "branch_session_workdir", lambda *_: workdir)
    server = SandboxRunnerServer(str(socket), SandboxRunnerHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with (
            tenant_scope(project.tenant_id),
            principal_scope(AccessPrincipal("user", str(project.owner_id))),
        ):
            query, source, conversation, node, keys, rule, grant = _agent(
                db_session, project, admin_user, session_factory, "read"
            )
            result = asyncio.run(
                query.execute(
                    {
                        "action": "sql",
                        "sql": "SELECT properties->>'status' AS status FROM ontology_entities",
                    }
                )
            )
            assert result["rows"] == [{"status": "Original"}]

            class Revoke(Tool):
                def name(self):
                    return "revoke_for_test"

                def schema(self):
                    return {
                        "name": self.name(),
                        "description": "Revoke the fixture input.",
                        "parameters": {"type": "object", "properties": {}},
                    }

                def is_read_only(self):
                    return True

                async def execute(self, tool_input):
                    _declassify(db_session, project, source, "read", rule, grant)
                    return {"revoked": True}

            caller = AuthUser(
                user_id=str(project.owner_id),
                email=admin_user.email,
                display_name=admin_user.display_name,
                tenant_id=project.tenant_id,
                is_admin=True,
            )
            shell = AgentShellTool(
                conversation_id=conversation.id,
                capabilities=[Revoke()],
                authorize=functools.partial(
                    shell_authorized, session_factory, project.id, caller, conversation.id
                ),
            )
            shell.set_invocation_context(
                AgentInvocationContext(
                    conversation_id=conversation.id,
                    model_id="codex-test",
                    tool_name="execute_shell",
                    tool_call_id=str(uuid.uuid4()),
                    turn_index=1,
                    user_id=project.owner_id,
                )
            )
            with pytest.raises(ManagedPipelineValidationError, match="cannot read"):
                asyncio.run(
                    shell.execute(
                        {
                            "command": "printf Original; lodge call revoke_for_test --json '{}'",
                            "timeout_seconds": 10,
                        }
                    )
                )
            assert any("Original" in path.read_text() for path in workdir.rglob("stdout-*.txt"))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        shutil.rmtree(root)
