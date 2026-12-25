"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("async_redis", "pipeline_actor_scope"),
]


def test_transform_run_reports_static_input_rows_and_empty_output_warning(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _datatable(
        db_session,
        project,
        name="Roster pages",
        columns=_columns("url", "content"),
        row_count=109,
    )
    parser = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Parse roster pages",
        kind=TransformKind.PYTHON.value,
        source_code="def transform(inputs):\n    return inputs['roster_pages'].iloc[0:0]\n",
        inputs=[
            {
                "kind": AssetKind.DATATABLE.value,
                "id": str(source.id),
                "name": "roster_pages",
            }
        ],
        created_by=admin_user.id,
    )
    db_session.add(parser)
    db_session.commit()

    output_id = uuid.uuid4()

    def _fake_execute(session: Session, transform: Transform, **_kwargs: Any) -> TransformResult:
        persist_transform_output(
            session,
            transform,
            output_id=output_id,
            pg_table_name="dt_empty_roster_output",
            row_count=0,
        )
        return TransformResult(
            output_datatable_id=output_id,
            pg_table_name="dt_empty_roster_output",
            row_count=0,
            columns=[],
        )

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.execution._execute_transform",
        _fake_execute,
    )
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": f"Empty transform diagnostics {uuid.uuid4()}",
            "retry_policy": {"max_attempts": 1},
            "nodes": [
                {
                    "node_key": "parse_rosters",
                    "node_type": "transform_run",
                    "display_name": "Parse rosters",
                    "config": {"transform_id": str(parser.id)},
                }
            ],
            "triggers": [
                {
                    "trigger_key": "manual",
                    "trigger_type": "manual",
                    "display_name": "Manual run",
                    "config": {},
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    started = admin_client.post(
        f"/api/admin/pipelines/definitions/{created.json()['id']}/runs",
        json={"run_key": "manual:empty-transform-diagnostics"},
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
    run_node = next(node for node in detail.json()["nodes"] if node["node_key"] == "parse_rosters")
    assert run_node["counts"]["input_binding_mode"] == "static"
    assert run_node["counts"]["input_row_count"] == 109
    assert run_node["counts"]["input_row_count_complete"] is True
    assert run_node["counts"]["output_row_count"] == 0
    assert run_node["counts"]["empty_output"] is True
    assert run_node["counts"]["warnings"] == [
        {
            "kind": "EmptyTransformOutput",
            "message": (
                "Transform received 109 input rows and produced 0 rows. The input binding "
                "succeeded; inspect the transform's filters and parser against the upstream data."
            ),
        }
    ]
    assert run_node["output_assets"][0]["row_count"] == 0


def test_transform_node_receives_runtime_upstream_datatable_input(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    make_queries = _create_transform(db_session, project, admin_user)
    original_input_id = uuid.uuid4()
    merge_evidence = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Merge evidence",
        kind=TransformKind.SQL.value,
        source_code="SELECT * FROM left_input",
        inputs=[
            {
                "kind": AssetKind.DATATABLE.value,
                "id": str(original_input_id),
                "name": "left_input",
            }
        ],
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
        output_id = make_output_id if transform.id == make_queries.id else merge_output_id
        pg_table_name = f"dt_{transform.display_name.lower().replace(' ', '_')}"
        persist_transform_output(
            session, transform, output_id=output_id, pg_table_name=pg_table_name, row_count=5
        )
        return TransformResult(
            output_datatable_id=output_id,
            pg_table_name=pg_table_name,
            row_count=5,
            columns=[],
        )

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.execution._execute_transform",
        _fake_execute,
    )

    payload = {
        "project_id": str(project.id),
        "name": f"Runtime transform inputs {uuid.uuid4()}",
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
                    "input_bindings": [
                        {
                            "upstream_node_key": "make_queries",
                            "asset_kind": AssetKind.DATATABLE.value,
                            "input_name": "left_input",
                            "role": "transform_output",
                        }
                    ],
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
        json={"run_key": "manual:runtime-transform-input"},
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
    assert observed_inputs["Merge evidence"] == [
        {
            "kind": AssetKind.DATATABLE.value,
            "id": str(make_output_id),
            "name": "left_input",
        }
    ]
    db_session.refresh(merge_evidence)
    assert merge_evidence.inputs == [
        {
            "kind": AssetKind.DATATABLE.value,
            "id": str(original_input_id),
            "name": "left_input",
        }
    ]


def test_transform_runtime_inputs_match_static_ids_before_upstream_order(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    make_contacts = _create_transform(db_session, project, admin_user, display_name="Make contacts")
    make_firecrawl = _create_transform(
        db_session,
        project,
        admin_user,
        display_name="Make firecrawl",
    )
    contacts_output_id = uuid.uuid4()
    firecrawl_output_id = uuid.uuid4()
    merge_output_id = uuid.uuid4()
    merge_evidence = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Merge ordered evidence",
        kind=TransformKind.PYTHON.value,
        source_code="def transform(inputs):\n    return inputs['contacts']\n",
        inputs=[
            {
                "kind": AssetKind.DATATABLE.value,
                "id": str(contacts_output_id),
                "name": "contacts",
            },
            {
                "kind": AssetKind.DATATABLE.value,
                "id": str(firecrawl_output_id),
                "name": "firecrawl",
            },
        ],
        created_by=admin_user.id,
    )
    db_session.add(merge_evidence)
    db_session.commit()
    db_session.refresh(merge_evidence)

    observed_inputs: dict[str, list[dict[str, Any]]] = {}

    def _fake_execute(
        session: Session,
        transform: Transform,
        **_kwargs: Any,
    ) -> TransformResult:
        observed_inputs[transform.display_name] = deepcopy(transform.inputs or [])
        output_id = merge_output_id
        if transform.id == make_contacts.id:
            output_id = contacts_output_id
        elif transform.id == make_firecrawl.id:
            output_id = firecrawl_output_id
        pg_table_name = f"dt_{transform.display_name.lower().replace(' ', '_')}"
        persist_transform_output(
            session, transform, output_id=output_id, pg_table_name=pg_table_name, row_count=5
        )
        return TransformResult(
            output_datatable_id=output_id,
            pg_table_name=pg_table_name,
            row_count=5,
            columns=[],
        )

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.execution._execute_transform",
        _fake_execute,
    )

    payload = {
        "project_id": str(project.id),
        "name": f"Runtime transform input ID match {uuid.uuid4()}",
        "retry_policy": {"max_attempts": 1},
        "nodes": [
            {
                "node_key": "make_contacts",
                "node_type": "transform_run",
                "display_name": "Make contacts",
                "config": {"transform_id": str(make_contacts.id)},
            },
            {
                "node_key": "make_firecrawl",
                "node_type": "transform_run",
                "display_name": "Make firecrawl",
                "config": {"transform_id": str(make_firecrawl.id)},
            },
            {
                "node_key": "merge_evidence",
                "node_type": "transform_run",
                "display_name": "Merge ordered evidence",
                "config": {
                    "transform_id": str(merge_evidence.id),
                    "upstream_node_keys": ["make_firecrawl", "make_contacts"],
                },
                "dependencies": [
                    {"node_key": "make_contacts"},
                    {"node_key": "make_firecrawl"},
                ],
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
        json={"run_key": "manual:runtime-transform-input-id-match"},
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
    observed_by_name = {entry["name"]: entry for entry in observed_inputs["Merge ordered evidence"]}
    assert observed_by_name == {
        "contacts": {
            "kind": AssetKind.DATATABLE.value,
            "id": str(contacts_output_id),
            "name": "contacts",
        },
        "firecrawl": {
            "kind": AssetKind.DATATABLE.value,
            "id": str(firecrawl_output_id),
            "name": "firecrawl",
        },
    }
    assert observed_inputs["Merge ordered evidence"] != [
        {
            "kind": AssetKind.DATATABLE.value,
            "id": str(firecrawl_output_id),
            "name": "contacts",
        },
        {
            "kind": AssetKind.DATATABLE.value,
            "id": str(contacts_output_id),
            "name": "firecrawl",
        },
    ]
