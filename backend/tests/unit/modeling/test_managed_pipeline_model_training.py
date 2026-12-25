"""Managed-pipeline ``model_train`` step: train, evaluate the candidate, reuse unchanged runs."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi import HTTPException

from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelComputeProfile,
    ModelRun,
    ModelVersion,
)
from backend.models.pipelines import ManagedPipelineRun
from backend.models.pipelines.enums import ManagedPipelineNodeType, ManagedPipelineRunStatus
from backend.models.pipelines.schemas import ManagedPipelineNodeSpec
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.managed_pipelines import model_snapshot_bridge
from backend.modules.managed_pipelines import model_training_runtime as runtime
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineModelEvidenceLost,
    ManagedPipelineValidationError,
)
from backend.modules.managed_pipelines.graph.execution import ExecutionNode, node_input_fingerprint
from backend.modules.managed_pipelines.model_training_inputs import resolve_dataset_tables
from backend.modules.managed_pipelines.node_roles import emitted_roles
from backend.modules.managed_pipelines.nodes.base import base_definition_for_node_type
from backend.modules.managed_pipelines.nodes.model_training import (
    EVALUATION_DATASET_ROLE,
    TRAINING_DATASET_ROLE,
)
from backend.modules.managed_pipelines.validation.refs import validate_node_config
from backend.modules.modeling.admission import ModelAdmissionError

INPUTS = "backend.modules.managed_pipelines.model_training_inputs"
RUNTIME = "backend.modules.managed_pipelines.model_training_runtime"
COMMON = "backend.modules.managed_pipelines.model_step_common"
NOW = datetime(2026, 10, 21, 8, 30, tzinfo=timezone.utc)


class _Nested:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *_exc: object) -> bool:
        return False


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

    def begin_nested(self) -> _Nested:
        return _Nested()


def _table(project: Project) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=None,
        live_transaction_id=uuid.uuid4(),
    )


def _run_node(assets: list[dict] | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_branch_id=None,
        node_key="train",
        node_type=ManagedPipelineNodeType.MODEL_TRAIN.value,
        status=ManagedPipelineRunStatus.PENDING.value,
        started_at=None,
        completed_at=None,
        input_fingerprints={},
        output_assets=list(assets or []),
        counts={},
        error_samples=[],
        skipped_reason=None,
        attempt_count=1,
    )


def _upstream(*assets: dict) -> SimpleNamespace:
    return SimpleNamespace(output_assets=list(assets))


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    monkeypatch.setattr(runtime, "seal_model_subject", lambda *args: None)
    tenant_id = uuid.uuid4()
    project = Project(id=uuid.uuid4(), tenant_id=tenant_id, name="Project")
    model = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project.id,
        project_branch_id=None,
        archived_at=None,
        task_type="video_events",
    )
    source = SimpleNamespace(
        id=uuid.uuid4(),
        model_id=model.id,
        project_id=project.id,
        tenant_id=tenant_id,
        project_branch_id=None,
        state="approved",
        version=3,
    )
    profile = SimpleNamespace(id=uuid.uuid4(), tenant_id=tenant_id, max_runtime_seconds=7200)
    training, held_out = _table(project), _table(project)
    session = _Session(
        {
            (ModelAsset, model.id): model,
            (ModelVersion, source.id): source,
            (ModelComputeProfile, profile.id): profile,
            (DataTable, training.id): training,
            (DataTable, held_out.id): held_out,
        }
    )
    captured: dict[str, object] = {"admitted": []}
    starts: list = []
    monkeypatch.setattr(
        f"{RUNTIME}.check_may_start",
        lambda _s, *, project, model, actor_id, body, definition_id=None: starts.append(
            (actor_id, body.run_kind)
        ),
    )
    monkeypatch.setattr(f"{RUNTIME}.resolve_source_version", lambda _s, *, model, config: source)
    monkeypatch.setattr(
        f"{COMMON}.resolve_compute_profile",
        lambda _s, *, model, override: SimpleNamespace(profile_id=profile.id),
    )
    monkeypatch.setattr(f"{RUNTIME}.table_content_digest", lambda _s, table: f"rows:{table.id}")
    monkeypatch.setattr(f"{RUNTIME}._previous_success", lambda _s, _node: None)

    def admit(_session, *, model, actor_id, body, videos):
        run = SimpleNamespace(
            id=uuid.uuid4(),
            body=body,
            actor_id=actor_id,
            phase="queued",
            progress={},
            reserved_cost_microusd=0,
            accrued_cost_microusd=0,
        )
        captured["admitted"].append(run)
        return run

    monkeypatch.setattr(f"{RUNTIME}.admit_model_run", admit)
    monkeypatch.setattr(
        f"{RUNTIME}.dispatch_model_run", lambda run_id: captured.update(enqueued=run_id)
    )
    return SimpleNamespace(
        project=project,
        model=model,
        source=source,
        profile=profile,
        training=training,
        held_out=held_out,
        session=session,
        captured=captured,
        starts=starts,
    )


def _node(world: SimpleNamespace, config: dict) -> ExecutionNode:
    return ExecutionNode(
        node_key="train",
        node_type="model_train",
        config={"model_id": str(world.model.id), **config},
        dependencies=[],
        enabled=True,
    )


def _dispatch(world: SimpleNamespace, config: dict, run_nodes: dict) -> SimpleNamespace:
    run_node = _run_node()
    world.session.rows[(ManagedPipelineRun, run_node.run_id)] = SimpleNamespace(id=run_node.run_id)
    runtime.dispatch_model_train_node(
        world.session,  # type: ignore[arg-type]
        project=world.project,
        definition_node=_node(world, config),
        run_node=run_node,  # type: ignore[arg-type]
        run_nodes={**run_nodes, "train": run_node},  # type: ignore[dict-item]
        actor_id=uuid.uuid4(),
        now=NOW,
    )
    return run_node


def test_model_train_is_a_registered_node_type_with_pickers() -> None:
    definition = base_definition_for_node_type(ManagedPipelineNodeType.MODEL_TRAIN.value)

    assert definition is not None
    assert definition.runtime_handler == "model_train"
    assert definition.executable_required_config == frozenset({"model_id"})
    properties = definition.draft_config_schema["properties"]
    pickers = {key: field.get("x-lodge-picker") for key, field in properties.items()}
    assert pickers["model_id"] == "model"
    assert pickers["source_model_version_id"] == "model_version"
    assert pickers["compute_profile_id"] == "compute_profile"
    assert pickers["training_datatable_id"] == pickers["evaluation_datatable_id"] == "datatable"
    assert emitted_roles(ManagedPipelineNodeType.MODEL_TRAIN.value) == ("model_candidate_version",)


def test_dispatch_trains_on_the_upstream_training_table_only(world: SimpleNamespace) -> None:
    upstream = _upstream(
        {
            "asset_kind": "datatable",
            "asset_id": str(world.training.id),
            "role": TRAINING_DATASET_ROLE,
        },
        {
            "asset_kind": "datatable",
            "asset_id": str(world.held_out.id),
            "role": EVALUATION_DATASET_ROLE,
        },
    )
    run_node = _dispatch(world, {"upstream_node_key": "labels"}, {"labels": upstream})

    (training_run,) = world.captured["admitted"]
    body = training_run.body
    assert body.run_kind == "train"
    assert body.source_model_version_id == world.source.id
    assert [binding.role for binding in body.inputs] == ["train"]
    assert body.inputs[0].transaction_id == world.training.live_transaction_id
    assert body.max_runtime_seconds == world.profile.max_runtime_seconds
    assert body.compute_profile_id is None
    assert "managed_pipeline_run_node_id" in body.parameters
    assert world.captured["enqueued"] == training_run.id
    assert run_node.status == ManagedPipelineRunStatus.RUNNING.value
    (asset,) = run_node.output_assets
    assert asset["role"] == runtime.TRAINING_RUN_ROLE
    assert asset["evaluation_table_id"] == str(world.held_out.id)
    assert asset["evaluation_transaction_id"] == str(world.held_out.live_transaction_id)
    assert asset["training_data_digest"] == f"rows:{world.training.id}"


def test_upstream_tables_resolve_by_role_and_refuse_ambiguity(world: SimpleNamespace) -> None:
    sole = _upstream({"asset_kind": "datatable", "asset_id": str(world.training.id)})
    training, evaluation = resolve_dataset_tables(
        world.session,  # type: ignore[arg-type]
        project=world.project,
        config={"upstream_node_key": "labels"},
        run_nodes={"labels": sole},  # type: ignore[dict-item]
        branch_id=None,
    )
    assert training.id == world.training.id and evaluation is None

    doubled = _upstream(
        {
            "asset_kind": "datatable",
            "asset_id": str(world.training.id),
            "role": TRAINING_DATASET_ROLE,
        },
        {
            "asset_kind": "datatable",
            "asset_id": str(world.held_out.id),
            "role": TRAINING_DATASET_ROLE,
        },
    )
    with pytest.raises(ManagedPipelineValidationError, match="2 tables with role"):
        resolve_dataset_tables(
            world.session,  # type: ignore[arg-type]
            project=world.project,
            config={"upstream_node_key": "labels"},
            run_nodes={"labels": doubled},  # type: ignore[dict-item]
            branch_id=None,
        )
    with pytest.raises(ManagedPipelineValidationError, match="different table"):
        resolve_dataset_tables(
            world.session,  # type: ignore[arg-type]
            project=world.project,
            config={
                "training_datatable_id": str(world.training.id),
                "evaluation_datatable_id": str(world.training.id),
            },
            run_nodes={},
            branch_id=None,
        )


def test_dispatch_without_a_training_table_fails_before_admission(world: SimpleNamespace) -> None:
    with pytest.raises(ManagedPipelineValidationError, match="no training table"):
        _dispatch(world, {"upstream_node_key": "labels"}, {"labels": _upstream()})
    assert world.captured["admitted"] == []


def _previous_success_on_the_same_rows(
    world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict, SimpleNamespace, SimpleNamespace]:
    """The step's config, its last successful run on today's rows, and that run's candidate."""

    candidate = SimpleNamespace(id=uuid.uuid4(), state="candidate", version=4)
    world.session.rows[(ModelVersion, candidate.id)] = candidate
    config = {"training_datatable_id": str(world.training.id)}
    identity = {
        "source_model_version_id": str(world.source.id),
        "training_data_digest": f"rows:{world.training.id}",
        "evaluation_data_digest": None,
    }
    previous_assets = [
        {
            "asset_kind": "model_run",
            "asset_id": str(uuid.uuid4()),
            "role": runtime.TRAINING_RUN_ROLE,
            **identity,
            "training_transaction_id": str(uuid.uuid4()),
        },
        {
            "asset_kind": "model_version",
            "asset_id": str(candidate.id),
            "role": runtime.CANDIDATE_VERSION_ROLE,
            "version": 4,
        },
    ]
    prior_run_id = uuid.UUID(previous_assets[0]["asset_id"])
    world.session.rows[(ModelRun, prior_run_id)] = SimpleNamespace(id=prior_run_id)
    previous = SimpleNamespace(
        id=uuid.uuid4(),
        output_assets=previous_assets,
        counts={"version": 4},
        input_fingerprints={
            "definition_node": node_input_fingerprint(_node(world, config), identity)
        },
    )
    monkeypatch.setattr(f"{RUNTIME}._previous_success", lambda _s, _node: previous)
    return config, previous, candidate


def test_unchanged_data_reuses_the_last_successful_run(
    world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    config, previous, candidate = _previous_success_on_the_same_rows(world, monkeypatch)
    previous_assets = previous.output_assets

    run_node = _dispatch(world, config, {})

    assert world.captured["admitted"] == []
    assert run_node.status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert run_node.output_assets == previous_assets
    assert run_node.output_assets is not previous_assets
    assert run_node.counts["phase"] == "reused_output"
    assert run_node.counts["reused_from_run_node_id"] == str(previous.id)
    assert run_node.input_fingerprints == previous.input_fingerprints

    # Asking to train regardless, or a retired candidate, trains again.
    _dispatch(world, {**config, "train_when_unchanged": True}, {})
    assert len(world.captured["admitted"]) == 1
    candidate.state = "retired"
    _dispatch(world, config, {})
    assert len(world.captured["admitted"]) == 2


def _refuse_sealing(monkeypatch: pytest.MonkeyPatch, refusal: type[Exception]) -> None:
    def refuse(*_args: object) -> None:
        raise refusal("The model's original inputs are unavailable")

    monkeypatch.setattr(runtime, "seal_model_subject", refuse)


def test_a_lost_input_snapshot_trains_again_instead_of_failing(
    world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The previous run's table snapshot was replaced, so nobody can verify its candidate."""

    config, previous, _candidate = _previous_success_on_the_same_rows(world, monkeypatch)

    _refuse_sealing(monkeypatch, ManagedPipelineModelEvidenceLost)
    run_node = _dispatch(world, config, {})

    (training_run,) = world.captured["admitted"]
    assert training_run.body.inputs[0].transaction_id == world.training.live_transaction_id
    assert world.captured["enqueued"] == training_run.id
    assert run_node.status == ManagedPipelineRunStatus.RUNNING.value
    assert run_node.input_fingerprints == previous.input_fingerprints


def test_a_refused_reader_fails_rather_than_training_again(
    world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    config, _previous, _candidate = _previous_success_on_the_same_rows(world, monkeypatch)

    _refuse_sealing(monkeypatch, ManagedPipelineValidationError)
    with pytest.raises(ManagedPipelineValidationError, match="original inputs are unavailable"):
        _dispatch(world, config, {})
    assert world.captured["admitted"] == []


@pytest.mark.parametrize(
    "status_code,code,lost",
    [
        (409, "model_input_evidence_missing", True),
        (409, "model_input_changed", False),
        (403, "model_content_unavailable", False),
    ],
)
def test_only_unverifiable_inputs_count_as_lost_evidence(
    monkeypatch: pytest.MonkeyPatch, status_code: int, code: str, lost: bool
) -> None:
    project = Project(id=uuid.uuid4(), tenant_id=uuid.uuid4(), name="Project")
    node = SimpleNamespace(project_id=project.id, run_id=uuid.uuid4())
    session = _Session(
        {
            (Project, project.id): project,
            (ManagedPipelineRun, node.run_id): SimpleNamespace(id=node.run_id),
        }
    )

    def refuse(*_args: object) -> None:
        raise HTTPException(status_code, {"code": code, "message": "refused"})

    monkeypatch.setattr(model_snapshot_bridge, "run_actor", lambda *_args: uuid.uuid4())
    monkeypatch.setattr(model_snapshot_bridge, "require_version", refuse)
    with pytest.raises(ManagedPipelineValidationError) as refusal:
        model_snapshot_bridge.seal_model_subject(session, node, SimpleNamespace())  # type: ignore[arg-type]
    assert isinstance(refusal.value, ManagedPipelineModelEvidenceLost) is lost


def test_a_transaction_the_previous_run_read_is_not_read_again(
    world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    previous = SimpleNamespace(
        id=uuid.uuid4(),
        counts={},
        input_fingerprints={"definition_node": "other"},
        output_assets=[
            {
                "role": runtime.TRAINING_RUN_ROLE,
                "training_transaction_id": str(world.training.live_transaction_id),
                "training_data_digest": "rows:remembered",
            }
        ],
    )
    monkeypatch.setattr(f"{RUNTIME}._previous_success", lambda _s, _node: previous)
    monkeypatch.setattr(
        f"{RUNTIME}.table_content_digest", lambda *_a: pytest.fail("the table was read again")
    )

    run_node = _dispatch(world, {"training_datatable_id": str(world.training.id)}, {})

    assert run_node.output_assets[0]["training_data_digest"] == "rows:remembered"


def _training_run(world: SimpleNamespace, **fields) -> SimpleNamespace:
    run = SimpleNamespace(
        id=uuid.uuid4(),
        model_id=world.model.id,
        project_id=world.project.id,
        requested_by=uuid.uuid4(),
        compute_profile_id=world.profile.id,
        max_runtime_seconds=3600,
        run_spec={"parameters": {"managed_pipeline_run_node_id": "x"}},
        status="succeeded",
        phase="completed",
        progress={},
        reserved_cost_microusd=0,
        accrued_cost_microusd=0,
        output_model_version_id=None,
        terminal_error_message=None,
        terminal_error_code=None,
    )
    for key, value in fields.items():
        setattr(run, key, value)
    world.session.rows[(ModelRun, run.id)] = run
    return run


def _training_asset(world: SimpleNamespace, run: SimpleNamespace, *, held_out: bool) -> dict:
    return {
        "asset_kind": "model_run",
        "asset_id": str(run.id),
        "role": runtime.TRAINING_RUN_ROLE,
        "evaluation_table_id": str(world.held_out.id) if held_out else None,
        "evaluation_transaction_id": (
            str(world.held_out.live_transaction_id) if held_out else None
        ),
    }


def test_reconcile_waits_then_evaluates_the_candidate_then_succeeds(
    world: SimpleNamespace,
) -> None:
    world.session.rows[(Project, world.project.id)] = world.project
    candidate = SimpleNamespace(
        id=uuid.uuid4(), model_id=world.model.id, state="candidate", version=4
    )
    world.session.rows[(ModelVersion, candidate.id)] = candidate
    run = _training_run(world, status="running")
    run_node = _run_node([_training_asset(world, run, held_out=True)])
    run_node.status = ManagedPipelineRunStatus.RUNNING.value

    assert runtime.reconcile_model_train_node(world.session, run_node, NOW) is False  # type: ignore[arg-type]
    assert run_node.counts["phase"] == "training"

    run.status = "succeeded"
    run.output_model_version_id = candidate.id
    assert runtime.reconcile_model_train_node(world.session, run_node, NOW) is False  # type: ignore[arg-type]
    (evaluation,) = world.captured["admitted"]
    assert evaluation.body.run_kind == "evaluate"
    assert evaluation.body.source_model_version_id == candidate.id
    assert evaluation.body.inputs[0].role == "evaluation"
    assert evaluation.body.inputs[0].transaction_id == world.held_out.live_transaction_id
    assert evaluation.actor_id == run.requested_by
    assert [a["role"] for a in run_node.output_assets] == [
        runtime.TRAINING_RUN_ROLE,
        runtime.CANDIDATE_VERSION_ROLE,
        runtime.EVALUATION_RUN_ROLE,
    ]

    evaluation_run = _training_run(world, status="succeeded")
    run_node.output_assets[2]["asset_id"] = str(evaluation_run.id)
    assert runtime.reconcile_model_train_node(world.session, run_node, NOW) is True  # type: ignore[arg-type]
    assert run_node.status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert run_node.counts == {
        "phase": "candidate_ready",
        "model_version_id": str(candidate.id),
        "version": 4,
    }


def test_reconcile_without_held_out_table_succeeds_on_the_candidate(world: SimpleNamespace) -> None:
    candidate = SimpleNamespace(
        id=uuid.uuid4(), model_id=world.model.id, state="candidate", version=4
    )
    world.session.rows[(ModelVersion, candidate.id)] = candidate
    run = _training_run(world, output_model_version_id=candidate.id)
    run_node = _run_node([_training_asset(world, run, held_out=False)])

    assert runtime.reconcile_model_train_node(world.session, run_node, NOW) is True  # type: ignore[arg-type]
    assert run_node.status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert world.captured["admitted"] == []


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_reconcile_reports_a_failed_training_run(world: SimpleNamespace, status: str) -> None:
    run = _training_run(world, status=status, terminal_error_message="runner_lost")
    run_node = _run_node([_training_asset(world, run, held_out=True)])

    assert runtime.reconcile_model_train_node(world.session, run_node, NOW) is True  # type: ignore[arg-type]
    expected = "cancelled" if status == "cancelled" else "failed"
    assert run_node.status == expected
    assert "runner_lost" in str(run_node.error_samples)


def test_refused_evaluation_keeps_the_candidate_and_fails_the_step(
    world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.session.rows[(Project, world.project.id)] = world.project
    candidate = SimpleNamespace(
        id=uuid.uuid4(), model_id=world.model.id, state="candidate", version=4
    )
    world.session.rows[(ModelVersion, candidate.id)] = candidate
    run = _training_run(world, output_model_version_id=candidate.id)
    run_node = _run_node([_training_asset(world, run, held_out=True)])

    def refuse(*_args, **_kwargs):
        raise ModelAdmissionError("budget", "monthly budget exhausted")

    monkeypatch.setattr(f"{RUNTIME}.admit_model_run", refuse)

    assert runtime.reconcile_model_train_node(world.session, run_node, NOW) is True  # type: ignore[arg-type]
    assert run_node.status == ManagedPipelineRunStatus.FAILED.value
    assert "version 4 was trained but not evaluated" in str(run_node.error_samples)
    assert [a["role"] for a in run_node.output_assets] == [
        runtime.TRAINING_RUN_ROLE,
        runtime.CANDIDATE_VERSION_ROLE,
    ]


def test_every_run_the_step_starts_passes_the_runs_api_checks(
    world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.session.rows[(Project, world.project.id)] = world.project
    candidate = SimpleNamespace(
        id=uuid.uuid4(), model_id=world.model.id, state="candidate", version=4
    )
    world.session.rows[(ModelVersion, candidate.id)] = candidate
    _dispatch(world, {"training_datatable_id": str(world.training.id)}, {})
    assert [kind for _actor, kind in world.starts] == ["train"]

    run = _training_run(world, output_model_version_id=candidate.id)
    run_node = _run_node([_training_asset(world, run, held_out=True)])

    def refuse(_session, *, project, model, actor_id, body):
        world.starts.append((actor_id, body.run_kind))
        raise ManagedPipelineValidationError("needs the release capability")

    monkeypatch.setattr(f"{RUNTIME}.check_may_start", refuse)

    assert runtime.reconcile_model_train_node(world.session, run_node, NOW) is True  # type: ignore[arg-type]
    assert world.starts[-1] == (run.requested_by, "evaluate")
    assert len(world.captured["admitted"]) == 1  # the training run only
    assert "needs the release capability" in str(run_node.error_samples)


def test_cancel_stops_whichever_run_is_active(
    world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _training_run(world, status="running")
    run_node = _run_node([_training_asset(world, run, held_out=True)])
    cancelled: list[uuid.UUID] = []
    monkeypatch.setattr(
        f"{RUNTIME}.request_model_run_cancel",
        lambda _s, *, run, actor_id: cancelled.append(run.id),
    )

    runtime.cancel_model_train_node(world.session, run_node)  # type: ignore[arg-type]

    assert cancelled == [run.id]


def _spec(config: dict) -> ManagedPipelineNodeSpec:
    return ManagedPipelineNodeSpec(node_key="train", node_type="model_train", config=config)


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({"training_datatable_id": None}, "needs a training table"),
        ({"upstream_node_key": "labels", "max_runtime_seconds": 30}, "max_runtime_seconds"),
        ({"upstream_node_key": "labels", "train_when_unchanged": "yes"}, "true or false"),
        ({"upstream_node_key": "labels", "parameters": ["x"]}, "parameters must be an object"),
    ],
)
def test_save_validation_refuses_bad_shapes(
    world: SimpleNamespace, config: dict, message: str
) -> None:
    world.model.tenant_id = world.project.tenant_id
    with pytest.raises(ManagedPipelineValidationError, match=message):
        validate_node_config(
            world.session,  # type: ignore[arg-type]
            world.project,
            _spec({"model_id": str(world.model.id), **config}),
        )


def test_save_validation_accepts_a_wired_step(world: SimpleNamespace) -> None:
    world.model.tenant_id = world.project.tenant_id
    validate_node_config(
        world.session,  # type: ignore[arg-type]
        world.project,
        _spec(
            {
                "model_id": str(world.model.id),
                "source_model_version_id": str(world.source.id),
                "upstream_node_key": "labels",
                "max_runtime_seconds": 3600,
            }
        ),
    )


def test_table_digest_ignores_row_order_and_lodge_row_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.models.tables.transactions import DataTableTransaction
    from backend.modules.managed_pipelines.model_training_inputs import (
        DIGEST_ROW_LIMIT,
        table_content_digest,
    )

    frames = iter(
        [
            pd.DataFrame({"__lodge_row_id": ["a", "b"], "key": ["g:1", "g:2"], "x": [1.0, 2.0]}),
            pd.DataFrame({"__lodge_row_id": ["c", "d"], "key": ["g:2", "g:1"], "x": [2.0, 1.0]}),
            pd.DataFrame({"__lodge_row_id": ["e", "f"], "key": ["g:2", "g:1"], "x": [2.5, 1.0]}),
        ]
    )
    monkeypatch.setattr(f"{INPUTS}.is_internal_column", lambda name: name.startswith("__lodge"))
    monkeypatch.setattr(f"{INPUTS}.read_transaction_rows", lambda _s, _tx: next(frames))
    table = SimpleNamespace(live_transaction_id=uuid.uuid4(), row_count=2)
    snapshot = SimpleNamespace(id=table.live_transaction_id, transaction_type="snapshot")
    session = _Session({(DataTableTransaction, table.live_transaction_id): snapshot})

    first = table_content_digest(session, table)  # type: ignore[arg-type]
    reordered = table_content_digest(session, table)  # type: ignore[arg-type]
    edited = table_content_digest(session, table)  # type: ignore[arg-type]

    assert first == reordered
    assert first != edited

    snapshot.transaction_type = "append"
    assert table_content_digest(session, table) == f"transaction:{table.live_transaction_id}"  # type: ignore[arg-type]

    # A table too large to read into the worker is identified by its transaction.
    snapshot.transaction_type = "snapshot"
    table.row_count = DIGEST_ROW_LIMIT + 1
    assert table_content_digest(session, table) == f"transaction:{table.live_transaction_id}"  # type: ignore[arg-type]


def test_progress_refuses_model_evidence_before_copying_values(monkeypatch):
    node = SimpleNamespace(counts={"public": "unchanged"})
    run = SimpleNamespace(
        id=uuid.uuid4(),
        phase="running",
        progress={"private": "stored value"},
        reserved_cost_microusd=1,
        accrued_cost_microusd=1,
    )

    def refuse(*args):
        raise ManagedPipelineValidationError("Original input unavailable")

    monkeypatch.setattr(runtime, "seal_model_subject", refuse)
    with pytest.raises(ManagedPipelineValidationError, match="Original input unavailable"):
        runtime._progress(object(), node, "training", run)
    assert node.counts == {"public": "unchanged"}
