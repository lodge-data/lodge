"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.models.documents.documents import Document
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("async_redis", "pipeline_actor_scope"),
]


def _seed_synced_documents(
    session: Session, project: Project, connector: ConnectorConfig
) -> list[uuid.UUID]:
    """The two documents a finished sync saved; steps record access over real rows."""
    documents = [
        Document(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            connector_config_id=connector.id,
            title=f"Synced email {index}",
            source_path=f"email/{uuid.uuid4()}.eml",
            mime_type="message/rfc822",
        )
        for index in range(2)
    ]
    session.add_all(documents)
    session.commit()
    return [document.id for document in documents]


def test_transform_node_receives_runtime_upstream_document_input(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_inputs = [
        {
            "kind": AssetKind.DOCUMENT.value,
            "name": "documents",
            "mode": "query",
            "where": {"source_type": "email"},
        }
    ]
    parse_documents = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Parse contact evidence",
        kind=TransformKind.PYTHON.value,
        operation_kind=TransformOperationKind.CODE.value,
        source_code="def transform(inputs):\n    return inputs['documents']\n",
        inputs=deepcopy(original_inputs),
        created_by=admin_user.id,
    )
    db_session.add(parse_documents)
    db_session.commit()
    db_session.refresh(parse_documents)

    observed_inputs: list[dict[str, Any]] = []
    output_id = uuid.uuid4()

    def _fake_execute(
        session: Session,
        transform: Transform,
        **_kwargs: Any,
    ) -> TransformResult:
        observed_inputs[:] = deepcopy(transform.inputs or [])
        persist_transform_output(
            session,
            transform,
            output_id=output_id,
            pg_table_name="dt_parsed_contact_evidence",
            row_count=2,
        )
        return TransformResult(
            output_datatable_id=output_id,
            pg_table_name="dt_parsed_contact_evidence",
            row_count=2,
            columns=[],
        )

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.execution._execute_transform",
        _fake_execute,
    )

    payload = {
        "project_id": str(project.id),
        "name": f"Runtime document inputs {uuid.uuid4()}",
        "retry_policy": {"max_attempts": 1},
        "nodes": [
            {
                "node_key": "sync_documents",
                "node_type": "connector_sync",
                "display_name": "Sync documents",
                "config": {"connector_id": str(connector.id), "dispatch_mode": "observe"},
            },
            {
                "node_key": "parse_documents",
                "node_type": "transform_run",
                "display_name": "Parse documents",
                "config": {
                    "transform_id": str(parse_documents.id),
                    "upstream_node_key": "sync_documents",
                    "input_bindings": [
                        {
                            "upstream_node_key": "sync_documents",
                            "input_name": "documents",
                            "role": "connector_output",
                        }
                    ],
                },
                "dependencies": [{"node_key": "sync_documents"}],
            },
        ],
        "triggers": [
            {
                "trigger_key": "manual",
                "trigger_type": "manual",
                "display_name": "Manual run",
                "config": {},
            },
            {
                "trigger_key": "after_sync",
                "trigger_type": "connector_completion",
                "display_name": "After connector sync",
                "config": {"connector_id": str(connector.id)},
            },
        ],
    }
    created = admin_client.post("/api/admin/pipelines/definitions", json=payload)
    assert created.status_code == 201, created.text

    document_ids = _seed_synced_documents(db_session, project, connector)
    _seed_connector_job(
        db_session,
        project=project,
        connector=connector,
        admin_user=admin_user,
        result_details={"processed_document_ids": [str(item) for item in document_ids]},
    )

    started = admin_client.post(
        f"/api/admin/pipelines/definitions/{created.json()['id']}/runs",
        json={"run_key": "manual:runtime-document-input"},
    )

    assert started.status_code == 202, started.text
    _advance_run_for_assertions(
        db_session,
        project=project,
        run_id=started.json()["id"],
        actor_id=admin_user.id,
    )
    detail = admin_client.get(f"/api/admin/pipelines/runs/{started.json()['id']}")
    assert detail.status_code == 200, detail.text
    _assert_unmapped_tables_noted(detail.json())
    assert observed_inputs == [
        {
            "kind": AssetKind.DOCUMENT.value,
            "name": "documents",
            "mode": "query",
            "where": {
                "source_type": "email",
                "ids": [str(item) for item in document_ids],
            },
        }
    ]
    db_session.refresh(parse_documents)
    assert parse_documents.inputs == original_inputs


def test_transform_node_defaults_canvas_datatable_input_without_saved_slots(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    make_queries = _create_transform(db_session, project, admin_user)
    merge_evidence = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Merge evidence without saved inputs",
        kind=TransformKind.PYTHON.value,
        operation_kind=TransformOperationKind.CODE.value,
        source_code="def transform(inputs):\n    return inputs['make_queries']\n",
        inputs=[],
        created_by=admin_user.id,
    )
    db_session.add(merge_evidence)
    db_session.commit()
    db_session.refresh(merge_evidence)

    make_output_id = uuid.uuid4()
    merge_output_id = uuid.uuid4()
    observed_inputs: dict[str, list[dict[str, Any]]] = {}

    def _fake_execute(
        session: Session,
        transform: Transform,
        **_kwargs: Any,
    ) -> TransformResult:
        observed_inputs[transform.display_name] = deepcopy(transform.inputs or [])
        result_id = make_output_id if transform.id == make_queries.id else merge_output_id
        pg_table_name = f"dt_{transform.display_name.lower().replace(' ', '_')[:32]}"
        persist_transform_output(
            session, transform, output_id=result_id, pg_table_name=pg_table_name, row_count=3
        )
        return TransformResult(
            output_datatable_id=result_id,
            pg_table_name=pg_table_name,
            row_count=3,
            columns=[],
        )

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.execution._execute_transform",
        _fake_execute,
    )

    payload = {
        "project_id": str(project.id),
        "name": f"Runtime inferred datatable input {uuid.uuid4()}",
        "retry_policy": {"max_attempts": 1},
        "nodes": [
            {
                "node_key": "make_queries",
                "node_type": "transform_run",
                "display_name": "Make queries",
                "config": {"transform_id": str(make_queries.id)},
            },
            {
                "node_key": "merge_evidence",
                "node_type": "transform_run",
                "display_name": "Merge evidence",
                "config": {
                    "transform_id": str(merge_evidence.id),
                    "upstream_node_key": "make_queries",
                },
                "dependencies": [{"node_key": "make_queries"}],
            },
        ],
        "triggers": [
            {
                "trigger_key": "manual",
                "trigger_type": "manual",
                "display_name": "Manual run",
                "config": {},
            }
        ],
    }
    created = admin_client.post("/api/admin/pipelines/definitions", json=payload)
    assert created.status_code == 201, created.text

    started = admin_client.post(
        f"/api/admin/pipelines/definitions/{created.json()['id']}/runs",
        json={"run_key": "manual:runtime-inferred-datatable-input"},
    )

    assert started.status_code == 202, started.text
    _advance_run_for_assertions(
        db_session,
        project=project,
        run_id=started.json()["id"],
        actor_id=admin_user.id,
    )
    detail = admin_client.get(f"/api/admin/pipelines/runs/{started.json()['id']}")
    assert detail.status_code == 200, detail.text
    _assert_unmapped_tables_noted(detail.json())
    assert observed_inputs["Merge evidence without saved inputs"] == [
        {
            "kind": AssetKind.DATATABLE.value,
            "id": str(make_output_id),
            "name": "make_queries",
        }
    ]
    db_session.refresh(merge_evidence)
    assert merge_evidence.inputs == []


def test_transform_node_defaults_canvas_document_input_without_saved_slots(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parse_documents = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Parse documents without saved inputs",
        kind=TransformKind.PYTHON.value,
        operation_kind=TransformOperationKind.CODE.value,
        source_code="def transform(inputs):\n    return inputs['sync_documents']\n",
        inputs=[],
        created_by=admin_user.id,
    )
    db_session.add(parse_documents)
    db_session.commit()
    db_session.refresh(parse_documents)

    output_id = uuid.uuid4()
    observed_inputs: list[dict[str, Any]] = []

    def _fake_execute(
        session: Session,
        transform: Transform,
        **_kwargs: Any,
    ) -> TransformResult:
        observed_inputs[:] = deepcopy(transform.inputs or [])
        persist_transform_output(
            session,
            transform,
            output_id=output_id,
            pg_table_name="dt_parsed_documents_without_saved_inputs",
            row_count=2,
        )
        return TransformResult(
            output_datatable_id=output_id,
            pg_table_name="dt_parsed_documents_without_saved_inputs",
            row_count=2,
            columns=[],
        )

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.execution._execute_transform",
        _fake_execute,
    )

    payload = {
        "project_id": str(project.id),
        "name": f"Runtime inferred document input {uuid.uuid4()}",
        "retry_policy": {"max_attempts": 1},
        "nodes": [
            {
                "node_key": "sync_documents",
                "node_type": "connector_sync",
                "display_name": "Sync documents",
                "config": {"connector_id": str(connector.id), "dispatch_mode": "observe"},
            },
            {
                "node_key": "parse_documents",
                "node_type": "transform_run",
                "display_name": "Parse documents",
                "config": {
                    "transform_id": str(parse_documents.id),
                    "upstream_node_key": "sync_documents",
                },
                "dependencies": [{"node_key": "sync_documents"}],
            },
        ],
        "triggers": [
            {
                "trigger_key": "manual",
                "trigger_type": "manual",
                "display_name": "Manual run",
                "config": {},
            },
            {
                "trigger_key": "after_sync",
                "trigger_type": "connector_completion",
                "display_name": "After connector sync",
                "config": {"connector_id": str(connector.id)},
            },
        ],
    }
    created = admin_client.post("/api/admin/pipelines/definitions", json=payload)
    assert created.status_code == 201, created.text

    document_ids = _seed_synced_documents(db_session, project, connector)
    _seed_connector_job(
        db_session,
        project=project,
        connector=connector,
        admin_user=admin_user,
        result_details={"processed_document_ids": [str(item) for item in document_ids]},
    )

    started = admin_client.post(
        f"/api/admin/pipelines/definitions/{created.json()['id']}/runs",
        json={"run_key": "manual:runtime-inferred-document-input"},
    )

    assert started.status_code == 202, started.text
    _advance_run_for_assertions(
        db_session,
        project=project,
        run_id=started.json()["id"],
        actor_id=admin_user.id,
    )
    detail = admin_client.get(f"/api/admin/pipelines/runs/{started.json()['id']}")
    assert detail.status_code == 200, detail.text
    _assert_unmapped_tables_noted(detail.json())
    assert observed_inputs == [
        {
            "kind": AssetKind.DOCUMENT.value,
            "name": "sync_documents",
            "mode": "query",
            "where": {"ids": [str(item) for item in document_ids]},
        }
    ]
    db_session.refresh(parse_documents)
    assert parse_documents.inputs == []
