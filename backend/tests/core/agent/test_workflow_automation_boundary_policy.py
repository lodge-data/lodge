from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.automation import Function
from backend.models.pipelines.schemas import ManagedPipelineDefinitionCreate
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import create_pipeline_definition
from backend.modules.managed_pipelines.function_runtime import (
    _execute_function_subprocess,
    _validate_function_boundary_policy,
)
from backend.modules.managed_pipelines.service import ManagedPipelineConflictError
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    make_tool,
    run_tool,
    seed_conversation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]


def _automation_definition_body(project: Project) -> ManagedPipelineDefinitionCreate:
    return ManagedPipelineDefinitionCreate(
        project_id=project.id,
        name="Blank",
        workspace_kind="workflow_automation",
    )


def test_control_workflow_automation_rejects_raw_function_nodes(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    existing_function = Function(
        project_id=project.id,
        name="Unvetted function",
        source_code="def run(context):\n    return context\n",
        created_by=admin_user.id,
    )
    db_session.add(existing_function)
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "shape",
                        "name": "Shape source",
                        "source_code": "def run(context):\n    return context\n",
                    }
                ],
                "nodes": [
                    {
                        "node_key": "bypass",
                        "node_type": "function_run",
                        "config": {"function_id": str(existing_function.id)},
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert "nodes is not accepted for Pipeline workflow generation" in result["message"]
    assert "agent_nodes for durable Lodge agent tasks" in result["message"]
    assert "ontology_nodes for ontology reads" in result["message"]


def test_control_workflow_automation_rejects_filesystem_function_code(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "read_file",
                        "name": "Read local file",
                        "source_code": (
                            "def run(context):\n"
                            "    with open('/tmp/source.csv') as handle:\n"
                            "        return {'outputs': [handle.read()]}\n"
                        ),
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert "line 2: `open` opens a file path" in result["message"]
    assert "open_input(staged_path)" in result["message"]
    assert "writeback_nodes for output delivery" in result["message"]


def test_control_workflow_automation_allows_safe_transform_introspection_helpers(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "shape",
                        "name": "Shape source",
                        "source_code": (
                            "def run(context):\n"
                            "    import pandas as pd\n"
                            "    inputs = context.get('inputs', [])\n"
                            "    if not isinstance(inputs, list):\n"
                            "        return {'outputs': []}\n"
                            "    frame = pd.DataFrame([{'old': 1}])\n"
                            "    frame = frame.rename(columns={'old': 'new'}).replace({None: ''})\n"
                            "    return {'outputs': [{\n"
                            "        'asset_kind': 'datatable',\n"
                            "        'display_name': 'Shape source',\n"
                            "        'rows': frame.to_dict(orient='records'),\n"
                            "    }]}\n"
                        ),
                    }
                ],
            },
        },
    )

    assert "error" not in result
    assert result["render_hint"] == "pipeline_generated_workflow"


@pytest.mark.parametrize(
    ("source_code", "blocked_detail"),
    [
        (
            "import pandas as pd\n\n"
            "def run(context):\n"
            "    frame = pd.read_csv('/tmp/source.csv')\n"
            "    return {'outputs': []}\n",
            "`pd.read_csv` is given `'/tmp/source.csv'`",
        ),
        (
            "from pandas import read_excel\n\n"
            "def run(context):\n"
            "    frame = read_excel('/tmp/source.xlsx')\n"
            "    return {'outputs': []}\n",
            "`read_excel` is given `'/tmp/source.xlsx'`",
        ),
        (
            "from pandas import read_csv as rc\n\n"
            "def run(context):\n"
            "    frame = rc('/tmp/source.csv')\n"
            "    return {'outputs': []}\n",
            "`rc` is given `'/tmp/source.csv'`",
        ),
        (
            "from pypdf import PdfReader\n\n"
            "def run(context):\n"
            "    reader = PdfReader('/tmp/source.pdf')\n"
            "    return {'outputs': []}\n",
            "`PdfReader` is given `'/tmp/source.pdf'`",
        ),
        (
            "import pandas as pd\n\n"
            "def run(context):\n"
            "    reader = getattr(pd, 'read_csv')\n"
            "    frame = reader('/tmp/source.csv')\n"
            "    return {'outputs': []}\n",
            "`getattr(pd, 'read_csv')` is used without being called",
        ),
        (
            "import pandas as pd\n\n"
            "def run(context):\n"
            "    frame = pd.DataFrame([{'x': 1}])\n"
            "    frame.to_csv('/tmp/out.csv')\n"
            "    return {'outputs': []}\n",
            "`frame.to_csv` is given `'/tmp/out.csv'`",
        ),
        (
            "from docx import Document\n\n"
            "def run(context):\n"
            "    document = Document()\n"
            "    document.save('/tmp/report.docx')\n"
            "    return {'outputs': []}\n",
            "`document.save` is given `'/tmp/report.docx'`",
        ),
    ],
)
def test_control_workflow_automation_rejects_approved_package_file_readers(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    source_code: str,
    blocked_detail: str,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "read_with_package",
                        "name": "Read with package",
                        "source_code": source_code,
                        "package_requirements": _package_requirements_for_source(source_code),
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert blocked_detail in result["message"]
    assert "connector_nodes with existing first-party connectors" in result["message"]
    assert "io.BytesIO/io.StringIO buffers" in result["message"]


def test_control_workflow_automation_allows_openpyxl_in_memory_workbook_transform(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "fill_workbook",
                        "name": "Fill workbook",
                        "source_code": (
                            "import base64\n"
                            "from io import BytesIO\n"
                            "import openpyxl\n\n"
                            "def run(context):\n"
                            "    source = context.get('inputs', [{}])[0]\n"
                            "    data = base64.b64decode(source.get('content_base64', ''))\n"
                            "    workbook = openpyxl.load_workbook(BytesIO(data), keep_vba=True)\n"
                            "    out = BytesIO()\n"
                            "    workbook.save(out)\n"
                            "    return {'outputs': [{'asset_kind': 'file', "
                            "'role': 'filled_workbook', "
                            "'filename': 'filled.xlsm', 'content_type': "
                            "'application/vnd.ms-excel.sheet.macroenabled.12', "
                            "'content_base64': "
                            "base64.b64encode(out.getvalue()).decode('ascii')}]}\n"
                        ),
                        "package_requirements": [],
                    }
                ],
            },
        },
    )

    assert "error" not in result
    assert result["render_hint"] == "pipeline_generated_workflow"


def _package_requirements_for_source(source_code: str) -> list[str]:
    requirements: list[str] = []
    if "pypdf" in source_code:
        requirements.append("pypdf")
    if "docx" in source_code:
        requirements.append("python-docx")
    return requirements


def test_control_workflow_automation_rejects_database_package_request(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "query_snowflake",
                        "name": "Query Snowflake",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                        "package_requirements": ["snowflake-connector-python"],
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert "package requirement snowflake-connector-python" in result["message"]


def test_control_workflow_automation_rejects_env_access_function_code(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "read_env",
                        "name": "Read env",
                        "source_code": (
                            "import os\n\n"
                            "def run(context):\n"
                            "    return {'outputs': [os.environ.get('TOKEN')]}\n"
                        ),
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert "import os" in result["message"]


def test_control_workflow_automation_rejects_unapproved_function_imports(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "dynamic_module",
                        "name": "Dynamic module",
                        "source_code": (
                            "import importlib\n\ndef run(context):\n    return {'outputs': []}\n"
                        ),
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert result["message"] == ("functions[0].source_code imports are not approved: importlib")
    # importlib maps to no requestable package, so there is no approve action.
    assert "package_approval" not in result


def test_control_workflow_automation_offers_package_approval_for_requestable_import(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """An undeclared but requestable package surfaces an approve action.

    Importing ``bs4`` without declaring ``beautifulsoup4`` should not dead-end
    with a bare error: the blocker names the requestable package so the operator
    can approve it and the agent can re-author with it declared.
    """
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "parse_html",
                        "name": "Parse HTML",
                        "source_code": (
                            "import bs4\n\ndef run(context):\n    return {'outputs': []}\n"
                        ),
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert "beautifulsoup4" in result["message"]
    approval = result["package_approval"]
    assert approval["blocked_imports"] == ["bs4"]
    assert approval["requestable_packages"] == ["beautifulsoup4"]
    assert approval["approve_action"] == "review_function_package_request"
    assert "beautifulsoup4" in approval["operator_prompt"]


def test_control_workflow_automation_rejects_wrong_function_entrypoint(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "shape_prices",
                        "name": "Shape prices",
                        "source_code": ("def transform(inputs):\n    return {'outputs': []}\n"),
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert result["message"] == (
        "functions[0].source_code must define exactly one `def run(context): ...` entrypoint."
    )


def test_function_runtime_revalidates_boundary_policy() -> None:
    function_asset = Function(
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        name="Network function",
        source_code=(
            "import requests\n\n"
            "def run(context):\n"
            "    return requests.get('https://api.example.com').json()\n"
        ),
        package_requirements=[],
    )

    with pytest.raises(ManagedPipelineConflictError) as exc:
        _validate_function_boundary_policy(function_asset)

    assert "cannot use network, filesystem, process, database, or cloud I/O" in str(exc.value)


def test_function_runtime_passes_node_settings_to_run_context() -> None:
    function_asset = Function(
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        name="Settings-aware function",
        source_code=(
            "def run(context):\n"
            "    return {'outputs': [{\n"
            "        'asset_kind': 'file',\n"
            "        'asset_id': None,\n"
            "        'role': 'audit_report',\n"
            "        'display_name': str(context['settings']['report_year']),\n"
            "    }]}\n"
        ),
        package_requirements=[],
    )

    manifest = _execute_function_subprocess(
        function_asset,
        {
            "settings": {"report_year": 2026},
            "inputs": [],
            "run": {"node_key": "compile_report"},
        },
        allowed_import_roots=set(),
    )

    assert manifest["outputs"][0]["display_name"] == "2026"


def test_function_runtime_collects_emit_output_streamed_outputs() -> None:
    """A fan-out function streams outputs via emit_output and returns an empty
    outputs[]; the runtime merges the streamed outputs into the manifest, so a
    large run is not bounded by the single-manifest cap."""
    function_asset = Function(
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        name="Fan-out function",
        source_code=(
            "def run(context):\n"
            "    for i in range(5):\n"
            "        emit_output({\n"
            "            'asset_kind': 'file',\n"
            "            'asset_id': None,\n"
            "            'role': 'page',\n"
            "            'display_name': 'page_' + str(i),\n"
            "        })\n"
            "    return {'outputs': []}\n"
        ),
        package_requirements=[],
    )

    manifest = _execute_function_subprocess(
        function_asset,
        {"settings": {}, "inputs": [], "run": {"node_key": "fan_out"}},
        allowed_import_roots=set(),
    )

    names = [o["display_name"] for o in manifest["outputs"]]
    assert names == ["page_0", "page_1", "page_2", "page_3", "page_4"]
