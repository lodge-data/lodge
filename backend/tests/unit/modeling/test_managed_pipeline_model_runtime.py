"""Managed-pipeline model prediction lifecycle tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelComputeProfile,
    ModelRun,
    ModelVersion,
)
from backend.models.pipelines.enums import ManagedPipelineNodeType, ManagedPipelineRunStatus
from backend.models.pipelines.schemas import ManagedPipelineNodeSpec
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.video import VideoAsset
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.graph.execution import ExecutionNode, node_input_fingerprint
from backend.modules.managed_pipelines.model_parameters import step_parameters
from backend.modules.managed_pipelines.model_runtime import (
    cancel_model_predict_node,
    dispatch_model_predict_node,
    reconcile_model_predict_node,
)
from backend.modules.managed_pipelines.node_roles import MODEL_PREDICTIONS_ROLE
from backend.modules.managed_pipelines.nodes.base import base_definition_for_node_type
from backend.modules.managed_pipelines.validation.refs import validate_node_config


class _Session:
    def __init__(self, rows: dict[tuple[type, uuid.UUID], object]) -> None:
        self.rows = rows
        self.added: list[object] = []
        self.committed = False

    def get(self, model: type, row_id: uuid.UUID) -> object | None:
        return self.rows.get((model, row_id))

    def add(self, row: object) -> None:
        self.added.append(row)

    def flush(self) -> None:
        return None

    def commit(self) -> None:
        self.committed = True


def _run_node(model_run_id: uuid.UUID | None = None) -> SimpleNamespace:
    assets = []
    if model_run_id is not None:
        assets.append(
            {
                "asset_kind": "model_run",
                "asset_id": str(model_run_id),
                "role": "model_prediction_run",
            }
        )
    return SimpleNamespace(
        id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_branch_id=None,
        node_key="predict",
        node_type=ManagedPipelineNodeType.MODEL_PREDICT.value,
        status=ManagedPipelineRunStatus.PENDING.value,
        started_at=None,
        completed_at=None,
        input_fingerprints={},
        output_assets=assets,
        counts={},
        error_samples=[],
        skipped_reason=None,
        attempt_count=1,
    )


def test_model_predict_node_definition_is_executable_and_bounded() -> None:
    definition = base_definition_for_node_type(ManagedPipelineNodeType.MODEL_PREDICT.value)

    assert definition is not None
    assert definition.runtime_handler == "model_predict"
    assert definition.executable_required_config == frozenset({"model_version_id"})
    assert {
        "requested_instances",
        "max_runtime_seconds",
        "compute_profile_id",
    }.issubset(definition.optional_config)


def test_dispatch_admits_immutable_prediction_run_and_enqueues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = uuid.uuid4()
    project = Project(id=uuid.uuid4(), tenant_id=tenant_id, name="Project")
    model = SimpleNamespace(id=uuid.uuid4(), project_id=project.id)
    version = SimpleNamespace(
        id=uuid.uuid4(),
        model_id=model.id,
        project_id=project.id,
        state="approved",
        artifact_sha256="a" * 64,
    )
    profile = SimpleNamespace(id=uuid.uuid4(), tenant_id=tenant_id, max_runtime_seconds=3600)
    table = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=tenant_id,
        project_branch_id=None,
        live_transaction_id=uuid.uuid4(),
    )
    model_run = SimpleNamespace(id=uuid.uuid4())
    session = _Session(
        {
            (ModelVersion, version.id): version,
            (ModelAsset, model.id): model,
            (ModelComputeProfile, profile.id): profile,
            (DataTable, table.id): table,
        }
    )
    captured: dict[str, object] = {}
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.model_runtime.admit_model_run",
        lambda _session, *, model, actor_id, body, videos: (
            captured.update(model=model, actor_id=actor_id, body=body, videos=videos) or model_run
        ),
    )
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.model_runtime.dispatch_model_run",
        lambda run_id: captured.update(enqueued=run_id),
    )
    node = ExecutionNode(
        node_key="predict",
        node_type="model_predict",
        config={
            "model_version_id": str(version.id),
            "compute_profile_id": str(profile.id),
            "input_datatable_id": str(table.id),
            "requested_instances": 2,
        },
        dependencies=[],
        enabled=True,
    )
    run_node = _run_node()
    actor_id = uuid.uuid4()

    dispatch_model_predict_node(
        session,  # type: ignore[arg-type]
        project=project,
        definition_node=node,
        run_node=run_node,  # type: ignore[arg-type]
        run_nodes={"predict": run_node},  # type: ignore[dict-item]
        actor_id=actor_id,
        now=datetime.now(timezone.utc),
    )

    body = captured["body"]
    assert body.run_kind == "batch_predict"
    assert body.source_model_version_id == version.id
    assert body.inputs[0].transaction_id == table.live_transaction_id
    assert body.requested_instances == 2
    assert captured["enqueued"] == model_run.id
    assert run_node.status == ManagedPipelineRunStatus.RUNNING.value
    assert session.committed is True


def test_reconcile_publishes_prediction_datatable() -> None:
    model_run = SimpleNamespace(
        id=uuid.uuid4(),
        status="succeeded",
        phase="provider_completed",
        progress={"percent": 100},
        reserved_cost_microusd=100,
        accrued_cost_microusd=50,
        output_datatable_id=uuid.uuid4(),
        source_model_version_id=uuid.uuid4(),
        terminal_error_message=None,
        provider_state={"prediction_transaction_id": str(uuid.uuid4())},
    )
    run_node = _run_node(model_run.id)
    run_node.status = ManagedPipelineRunStatus.RUNNING.value
    session = _Session({(ModelRun, model_run.id): model_run})

    assert reconcile_model_predict_node(
        session,  # type: ignore[arg-type]
        run_node,  # type: ignore[arg-type]
        datetime.now(timezone.utc),
    )
    assert run_node.status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert run_node.output_assets == [
        {
            "asset_kind": "datatable",
            "asset_id": str(model_run.output_datatable_id),
            "role": MODEL_PREDICTIONS_ROLE,
            "model_run_id": str(model_run.id),
            "model_version_id": str(model_run.source_model_version_id),
            "transaction_id": model_run.provider_state["prediction_transaction_id"],
        }
    ]


def test_pipeline_cancel_requests_cooperative_model_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model_run = SimpleNamespace(id=uuid.uuid4(), requested_by=uuid.uuid4())
    run_node = _run_node(model_run.id)
    session = _Session({(ModelRun, model_run.id): model_run})
    captured: dict[str, object] = {}
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.model_runtime.request_model_run_cancel",
        lambda _session, *, run, actor_id: captured.update(run=run, actor_id=actor_id),
    )

    cancel_model_predict_node(session, run_node)  # type: ignore[arg-type]

    assert captured == {"run": model_run, "actor_id": model_run.requested_by}


def _predict_node(profile_owner: str) -> tuple[Project, _Session, ManagedPipelineNodeSpec]:
    project = Project(id=uuid.uuid4(), tenant_id=uuid.uuid4(), name="Project")
    version = SimpleNamespace(
        id=uuid.uuid4(), project_id=project.id, tenant_id=project.tenant_id, state="approved"
    )
    profile_tenant = {
        "project": project.tenant_id,
        "other": uuid.uuid4(),
        "global": None,
    }[profile_owner]
    profile = SimpleNamespace(id=uuid.uuid4(), tenant_id=profile_tenant)
    table = SimpleNamespace(id=uuid.uuid4(), project_id=project.id, tenant_id=project.tenant_id)
    session = _Session(
        {
            (ModelVersion, version.id): version,
            (ModelComputeProfile, profile.id): profile,
            (DataTable, table.id): table,
        }
    )
    node = ManagedPipelineNodeSpec(
        node_key="predictions",
        node_type=ManagedPipelineNodeType.MODEL_PREDICT.value,
        config={
            "model_version_id": str(version.id),
            "input_datatable_id": str(table.id),
            "compute_profile_id": str(profile.id),
        },
    )
    return project, session, node


def test_model_predict_config_accepts_a_compute_profile_of_the_project_tenant() -> None:
    project, session, node = _predict_node("project")

    validate_node_config(session, project, node)  # type: ignore[arg-type]


@pytest.mark.parametrize("profile_owner", ["other", "global"])
def test_model_predict_config_rejects_a_compute_profile_outside_the_tenant(
    profile_owner: str,
) -> None:
    project, session, node = _predict_node(profile_owner)

    with pytest.raises(ManagedPipelineValidationError, match="compute_profile_id belongs to"):
        validate_node_config(session, project, node)  # type: ignore[arg-type]


# --------------------------------------------------------------------------------------------
# Video prediction input with a context table (one pipeline run per uploaded game video)
# --------------------------------------------------------------------------------------------
def _video_fixture(task_type: str = "video_events"):
    tenant_id = uuid.uuid4()
    project = Project(id=uuid.uuid4(), tenant_id=tenant_id, name="Project")
    model = SimpleNamespace(id=uuid.uuid4(), project_id=project.id, task_type=task_type)
    version = SimpleNamespace(
        id=uuid.uuid4(),
        model_id=model.id,
        project_id=project.id,
        tenant_id=tenant_id,
        state="approved",
        artifact_sha256="b" * 64,
    )
    profile = SimpleNamespace(id=uuid.uuid4(), tenant_id=tenant_id, max_runtime_seconds=3600)
    video = SimpleNamespace(
        id=uuid.uuid4(), project_id=project.id, tenant_id=tenant_id, archived_at=None
    )
    plays = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=tenant_id,
        project_branch_id=None,
        live_transaction_id=uuid.uuid4(),
    )
    rows = {
        (ModelVersion, version.id): version,
        (ModelAsset, model.id): model,
        (ModelComputeProfile, profile.id): profile,
        (VideoAsset, video.id): video,
        (DataTable, plays.id): plays,
    }
    return project, model, version, profile, video, plays, rows


def _upstream_plays_node(plays) -> SimpleNamespace:
    node = _run_node()
    node.node_key = "plays"
    node.status = ManagedPipelineRunStatus.SUCCEEDED.value
    node.output_assets = [{"asset_kind": "datatable", "asset_id": str(plays.id), "role": "output"}]
    return node


def test_dispatch_binds_video_and_upstream_context_and_authorizes_as_actor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, model, version, profile, video, plays, rows = _video_fixture()
    session = _Session(rows)
    captured: dict[str, object] = {}
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.model_runtime._authorized_video",
        lambda _session, *, project, video_id, actor_id: (
            captured.update(authorized=(video_id, actor_id)) or "authorized"
        ),
    )
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.model_runtime.admit_model_run",
        lambda _session, *, model, actor_id, body, videos: (
            captured.update(body=body, videos=videos) or SimpleNamespace(id=uuid.uuid4())
        ),
    )
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.model_runtime.dispatch_model_run", lambda run_id: None
    )
    node = ExecutionNode(
        node_key="predict",
        node_type="model_predict",
        config={
            "model_version_id": str(version.id),
            "compute_profile_id": str(profile.id),
            "prediction_video_id": str(video.id),
            "context_upstream_node_key": "plays",
            "parameters": {"game_id": "401638610"},
        },
        dependencies=["plays"],
        enabled=True,
    )
    run_node = _run_node()
    actor_id = uuid.uuid4()

    dispatch_model_predict_node(
        session,  # type: ignore[arg-type]
        project=project,
        definition_node=node,
        run_node=run_node,  # type: ignore[arg-type]
        run_nodes={"predict": run_node, "plays": _upstream_plays_node(plays)},  # type: ignore[dict-item]
        actor_id=actor_id,
        now=datetime.now(timezone.utc),
    )

    body = captured["body"]
    assert [(b.role, b.kind) for b in body.inputs] == [
        ("prediction", "video"),
        ("context", "datatable"),
    ]
    assert body.inputs[0].video_id == video.id
    assert body.inputs[1].table_id == plays.id
    assert body.inputs[1].transaction_id == plays.live_transaction_id
    assert body.parameters == {
        "game_id": "401638610",
        "managed_pipeline_run_node_id": str(run_node.id),
    }
    assert captured["authorized"] == (video.id, actor_id)
    assert captured["videos"] == {video.id: "authorized"}
    expected = node_input_fingerprint(
        node,
        {
            "model_version_id": str(version.id),
            "model_artifact_sha256": version.artifact_sha256,
            "resolved_compute_profile_id": str(profile.id),
            "prediction_video_id": str(video.id),
            "context_transaction_id": str(plays.live_transaction_id),
        },
    )
    assert run_node.input_fingerprints["definition_node"] == expected


def test_dispatch_refuses_a_video_the_actor_cannot_read(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import HTTPException

    project, model, version, profile, video, plays, rows = _video_fixture()
    session = _Session(rows)
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.agent_task_conversation.agent_actor",
        lambda _session, _project, actor_id: SimpleNamespace(id=actor_id),
    )
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.agent_task_conversation.auth_user_for",
        lambda user, project: SimpleNamespace(user_id=str(user.id)),
    )

    def deny(*_args, **_kwargs):
        raise HTTPException(status_code=404, detail="Video not found")

    monkeypatch.setattr("backend.api.modeling.run_input_access.authorize_video", deny)
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.model_runtime.admit_model_run",
        lambda *_a, **_k: pytest.fail("a run must not be admitted for an unreadable video"),
    )
    node = ExecutionNode(
        node_key="predict",
        node_type="model_predict",
        config={
            "model_version_id": str(version.id),
            "compute_profile_id": str(profile.id),
            "prediction_video_id": str(video.id),
        },
        dependencies=[],
        enabled=True,
    )
    run_node = _run_node()

    with pytest.raises(
        ManagedPipelineValidationError, match="not readable by the pipeline's actor"
    ):
        dispatch_model_predict_node(
            session,  # type: ignore[arg-type]
            project=project,
            definition_node=node,
            run_node=run_node,  # type: ignore[arg-type]
            run_nodes={"predict": run_node},  # type: ignore[dict-item]
            actor_id=uuid.uuid4(),
            now=datetime.now(timezone.utc),
        )


def _video_spec(config_extra: dict, task_type: str = "video_events"):
    project, model, version, profile, video, plays, rows = _video_fixture(task_type)
    session = _Session(rows)
    config = {"model_version_id": str(version.id)}
    for key, value in config_extra.items():
        config[key] = {"video": str(video.id), "plays": str(plays.id)}.get(value, value)
    node = ManagedPipelineNodeSpec(
        node_key="predict", node_type=ManagedPipelineNodeType.MODEL_PREDICT.value, config=config
    )
    return project, session, node


def test_model_predict_config_accepts_a_video_with_a_context_table() -> None:
    project, session, node = _video_spec(
        {"prediction_video_id": "video", "context_datatable_id": "plays"}
    )

    validate_node_config(session, project, node)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("extra", "task_type", "message"),
    [
        (
            {"prediction_video_id": "video", "input_datatable_id": "plays"},
            "video_events",
            "exactly one of",
        ),
        ({}, "video_events", "exactly one of"),
        (
            {"input_datatable_id": "plays", "context_datatable_id": "plays"},
            "video_events",
            "accompanies a prediction_video_id only",
        ),
        (
            {
                "prediction_video_id": "video",
                "context_datatable_id": "plays",
                "context_upstream_node_key": "x",
            },
            "video_events",
            "at most one of",
        ),
        (
            {"prediction_video_id": "video"},
            "tabular_classification",
            "requires a video events model",
        ),
    ],
)
def test_model_predict_config_rejects_bad_video_shapes(
    extra: dict, task_type: str, message: str
) -> None:
    project, session, node = _video_spec(extra, task_type)

    with pytest.raises(ManagedPipelineValidationError, match=message):
        validate_node_config(session, project, node)  # type: ignore[arg-type]


def _succeeded_model_run() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        status="succeeded",
        phase="provider_completed",
        progress={"percent": 100},
        reserved_cost_microusd=100,
        accrued_cost_microusd=50,
        output_datatable_id=uuid.uuid4(),
        source_model_version_id=uuid.uuid4(),
        terminal_error_message=None,
        provider_state={},
    )


def test_reconcile_gives_the_prediction_table_its_template_mapping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.modules.managed_pipelines.model_runtime as runtime

    model_run = _succeeded_model_run()
    template_id = uuid.uuid4()
    run_node = _run_node(model_run.id)
    run_node.output_assets[0][runtime.OUTPUT_MAPPING_TEMPLATE_KEY] = str(template_id)
    calls: list[tuple[object, uuid.UUID]] = []
    monkeypatch.setattr(
        runtime,
        "ensure_prediction_mapping",
        lambda _session, *, run, template_id: calls.append((run, template_id)),
    )
    session = _Session({(ModelRun, model_run.id): model_run})

    assert reconcile_model_predict_node(
        session,  # type: ignore[arg-type]
        run_node,  # type: ignore[arg-type]
        datetime.now(timezone.utc),
    )
    assert calls == [(model_run, template_id)]
    assert run_node.status == ManagedPipelineRunStatus.SUCCEEDED.value


def test_reconcile_fails_the_step_when_the_template_does_not_fit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.modules.managed_pipelines.model_runtime as runtime
    from backend.modules.modeling.prediction_mappings import PredictionMappingError

    model_run = _succeeded_model_run()
    run_node = _run_node(model_run.id)
    run_node.output_assets[0][runtime.OUTPUT_MAPPING_TEMPLATE_KEY] = str(uuid.uuid4())

    def refuse(_session, *, run, template_id):
        raise PredictionMappingError("the template mapping does not fit the prediction table")

    monkeypatch.setattr(runtime, "ensure_prediction_mapping", refuse)
    session = _Session({(ModelRun, model_run.id): model_run})

    assert reconcile_model_predict_node(
        session,  # type: ignore[arg-type]
        run_node,  # type: ignore[arg-type]
        datetime.now(timezone.utc),
    )
    assert run_node.status == ManagedPipelineRunStatus.FAILED.value
    assert "does not fit" in run_node.error_samples[0]["message"]


def test_model_predict_config_checks_the_output_mapping_template(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.modules.modeling.prediction_mappings as prediction_mappings

    template_id = uuid.uuid4()
    seen: list[uuid.UUID] = []
    monkeypatch.setattr(
        prediction_mappings,
        "template_mapping",
        lambda _session, template, *, project_id, tenant_id: seen.append(template),
    )
    project, session, node = _video_spec(
        {"prediction_video_id": "video", "output_mapping_template_id": str(template_id)}
    )
    validate_node_config(session, project, node)  # type: ignore[arg-type]
    assert seen == [template_id]

    def refuse(_session, template, *, project_id, tenant_id):
        raise prediction_mappings.PredictionMappingError(
            "output_mapping_template_id is not a mapping in this project"
        )

    monkeypatch.setattr(prediction_mappings, "template_mapping", refuse)
    with pytest.raises(ManagedPipelineValidationError, match="not a mapping in this project"):
        validate_node_config(session, project, node)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("game", "must be an object"),
        ({"managed_pipeline_run_node_id": "x"}, "pipeline sets it"),
        ({"x": float("nan")}, "plain JSON"),
        ({"x": object()}, "plain JSON"),
        ({"x": "y" * 20_000}, "exceed"),
    ],
)
def test_model_step_parameters_are_refused_when_unusable(raw: object, message: str) -> None:
    with pytest.raises(ManagedPipelineValidationError, match=message):
        step_parameters(raw)


def test_model_step_parameters_pass_through_plain_objects() -> None:
    assert step_parameters(None) == {}
    assert step_parameters({"game_id": "401638610", "fps": 10}) == {
        "game_id": "401638610",
        "fps": 10,
    }


def test_the_run_contract_bounds_parameters_for_every_caller() -> None:
    from pydantic import ValidationError

    from backend.modules.modeling.contracts import ModelRunCreate

    with pytest.raises(ValidationError, match="exceed"):
        ModelRunCreate(
            run_kind="batch_predict",
            max_runtime_seconds=600,
            inputs=[{"role": "prediction", "kind": "video", "video_id": str(uuid.uuid4())}],
            source_model_version_id=uuid.uuid4(),
            parameters={"x": "y" * 20_000},
        )
