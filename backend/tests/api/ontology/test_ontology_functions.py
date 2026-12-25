"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.models.automation import (
    Function,
    FunctionPackageAccessRequest,
    FunctionRunManifest,
)
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_review_function_package_request_approves_package(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    request = FunctionPackageAccessRequest(
        tenant_id=project.tenant_id,
        project_id=project.id,
        package_name="pypdf",
        version_specifier="==5.0.0",
        status="requested",
        requested_by=admin_user.id,
    )
    db_session.add(request)
    db_session.commit()
    db_session.refresh(request)

    response = admin_client.patch(
        f"/api/ontology/function-package-requests/{request.id}",
        json={"status": "approved"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "approved"
    assert body["reviewed_by"] == str(admin_user.id)
    db_session.expire_all()
    updated = db_session.get(FunctionPackageAccessRequest, request.id)
    assert updated is not None
    assert updated.status == "approved"
    assert updated.reviewed_by == admin_user.id
    assert updated.reviewed_at is not None


def test_dry_run_function_does_not_materialize_manifest(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    function_asset = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Preview rows",
        source_code=(
            "def run(context):\n"
            "    rows = context['inputs']\n"
            "    return {'outputs': [\n"
            "        {'asset_kind': 'datatable', 'display_name': 'Preview', 'rows': rows}\n"
            "    ]}\n"
        ),
        created_by=admin_user.id,
    )
    db_session.add(function_asset)
    db_session.commit()
    db_session.refresh(function_asset)

    response = admin_client.post(
        f"/api/ontology/functions/{function_asset.id}/dry-run",
        json={"inputs": [{"symbol": "BTC", "price": 100}]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["dry_run"] is True
    assert body["materialized"] is False
    assert body["manifest"]["outputs"][0]["rows"] == [{"symbol": "BTC", "price": 100}]
    manifests = db_session.exec(select(FunctionRunManifest)).all()
    assert manifests == []


def test_package_preview_is_queued_and_cancellable(
    admin_client, db_session, project, admin_user, monkeypatch
) -> None:
    from backend.modules.managed_pipelines import function_preview_run_kind

    monkeypatch.setattr(function_preview_run_kind, "dispatch_preview", lambda **_kwargs: None)
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Preview SciPy",
        source_code="import scipy\ndef run(context):\n    return {'outputs': []}\n",
        package_requirements=["scipy"],
        created_by=admin_user.id,
    )
    db_session.add(function)
    db_session.add(
        FunctionPackageAccessRequest(
            tenant_id=project.tenant_id,
            project_id=project.id,
            package_name="scipy",
            status="approved",
            requested_by=admin_user.id,
            reviewed_by=admin_user.id,
        )
    )
    db_session.commit()
    response = admin_client.post(f"/api/ontology/functions/{function.id}/dry-run-jobs", json={})
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "queued"
    location = response.headers["location"]
    assert admin_client.get(location).json()["phase"] == "Waiting for a worker"
    cancelled = admin_client.post(location + "/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["cancel_requested"] is True


def test_archive_function(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """Archiving is what is left of the review endpoint.

    Source approval was retired with the draft/approved lifecycle: an
    function runs inside the project branch it was authored in. The
    transform-only AST policy, the import-root allowlist, and package
    approvals still enforce on every run - see
    test_admin_managed_pipelines_function_run_guards.py.
    """
    function_asset = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Wrong report",
        source_code="def run(context):\n    return {'outputs': []}\n",
        created_by=admin_user.id,
    )
    db_session.add(function_asset)
    db_session.commit()
    db_session.refresh(function_asset)

    response = admin_client.patch(
        f"/api/ontology/functions/{function_asset.id}",
    )

    assert response.status_code == 200, response.text
    db_session.expire_all()
    updated = db_session.get(Function, function_asset.id)
    assert updated is not None
    assert updated.archived_at is not None


_ORDINARY_VALUE_SOURCE = (
    "import io\n"
    "import pandas as pd\n\n"
    "class Row:\n"
    "    pass\n\n"
    "def run(context):\n"
    "    # Rates documented at https://example.com/rates\n"
    "    values = [1, 2, 3]\n"
    "    values.remove(2)\n"
    "    row = Row()\n"
    "    setattr(row, 'total', sum(values))\n"
    "    buf = io.StringIO()\n"
    "    buf.write(pd.DataFrame({'v': values}).to_csv(index=False))\n"
    "    return {'outputs': [{'asset_kind': 'datatable', 'display_name': 'Checked',\n"
    "        'rows': [{'total': getattr(row, 'total'), 'csv': buf.getvalue(),\n"
    "                  'has_total': 'total' in dir(row)}]}]}\n"
)


def test_create_function_accepts_ordinary_value_methods(
    admin_client: TestClient,
    project: Project,
) -> None:
    response = admin_client.post(
        "/api/ontology/functions",
        json={
            "project_id": str(project.id),
            "name": "Ordinary value methods",
            "source_code": _ORDINARY_VALUE_SOURCE,
        },
    )

    assert response.status_code == 201, response.text


def test_create_function_refuses_aliased_file_open(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    response = admin_client.post(
        "/api/ontology/functions",
        json={
            "project_id": str(project.id),
            "name": "Aliased open",
            "source_code": (
                "import io as stream\n\n"
                "def run(context):\n"
                "    return {'outputs': [stream.open('/etc/passwd').read()]}\n"
            ),
        },
    )

    assert response.status_code == 422, response.text
    assert "line 4: `stream.open` opens a file path" in response.json()["detail"]
    assert db_session.exec(select(Function).where(Function.name == "Aliased open")).all() == []


def test_dry_run_executes_previously_refused_value_methods(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    function_asset = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Value methods",
        source_code=_ORDINARY_VALUE_SOURCE,
        created_by=admin_user.id,
    )
    db_session.add(function_asset)
    db_session.commit()
    db_session.refresh(function_asset)

    response = admin_client.post(
        f"/api/ontology/functions/{function_asset.id}/dry-run",
        json={"inputs": []},
    )

    assert response.status_code == 200, response.text
    assert response.json()["manifest"]["outputs"][0]["rows"] == [
        {"total": 4, "csv": "v\n1\n3\n", "has_total": True}
    ]


def test_update_function_source_refuses_builtins_reflection(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    original = "def run(context):\n    return {'outputs': []}\n"
    function_asset = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Reflection edit",
        source_code=original,
        created_by=admin_user.id,
    )
    db_session.add(function_asset)
    db_session.commit()
    db_session.refresh(function_asset)

    response = admin_client.patch(
        f"/api/ontology/functions/{function_asset.id}/source",
        json={
            "source_code": (
                "def run(context):\n"
                "    return {'outputs': [len.__self__.open('/etc/passwd').read()]}\n"
            )
        },
    )

    assert response.status_code == 422, response.text
    assert "line 2: `len.__self__` reaches interpreter internals" in response.json()["detail"]
    db_session.expire_all()
    assert db_session.get(Function, function_asset.id).source_code == original
