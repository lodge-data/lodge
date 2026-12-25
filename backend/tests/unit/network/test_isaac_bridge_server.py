from __future__ import annotations

import hashlib
import io
import json
import sys
import time
from pathlib import Path

import pytest

from backend.tests.support.isaac_world_scene_helpers import stage_world_inputs
from integrations.isaac_sim import bridge_process
from integrations.isaac_sim.bridge_server import (
    Task,
    TaskStore,
    executable_path,
    validate_bind_host,
)
from integrations.isaac_sim.franka_pick_place import EventWriter


def _store(tmp_path: Path) -> TaskStore:
    runner = Path(__file__).resolve().parents[2] / "fixtures" / "fake_isaac_executor.py"
    return TaskStore(
        state_dir=tmp_path / "state",
        isaac_python=Path(sys.executable),
        runners={
            "isaac.franka.pick_place.v1": runner,
            "isaac.franka.open_drawer.v1": runner,
            "isaac.articulation.command.v1": runner,
            "isaac.vacuum.transfer.v1": runner,
            "isaac.franka.bound_transfer.v1": runner,
            "isaac.h1.navigate.v1": runner,
            "isaac.world.observe.v1": runner,
        },
    )


def _request(*, wait_seconds: float = 0, post_result_wait_seconds: float = 0) -> dict[str, object]:
    return {
        "protocol_version": "lodge.external-task.v1",
        "operation_run_id": "11111111-1111-4111-8111-111111111111",
        "task_type": "isaac.franka.pick_place.v1",
        "world_snapshot": {
            "id": "66666666-6666-4666-8666-666666666666",
            "site_model_id": "77777777-7777-4777-8777-777777777777",
            "content_hash": "a" * 64,
            "captured_at": "2026-08-20T12:00:00+00:00",
        },
        "roles": {
            role: [
                {
                    "entity_id": identifier,
                    "name": role.title(),
                    "position_m": position,
                    "geometry": {"kind": "box", "dimensions_m": dimensions},
                }
            ]
            for role, identifier, position, dimensions in (
                (
                    "manipulator",
                    "22222222-2222-4222-8222-222222222222",
                    [0.0, 0.0, 0.0],
                    [0.6, 0.6, 1.2],
                ),
                (
                    "payload",
                    "33333333-3333-4333-8333-333333333333",
                    [0.25, 0.0, 0.1],
                    [0.1, 0.1, 0.2],
                ),
                (
                    "destination",
                    "44444444-4444-4444-8444-444444444444",
                    [0.4, -0.2, 0.0],
                    [0.5, 0.5, 0.1],
                ),
            )
        },
        "root_frame": {"entity_id": "55555555-5555-4555-8555-555555555555"},
        "parameters": {
            "wait_seconds": wait_seconds,
            "post_result_wait_seconds": post_result_wait_seconds,
        },
    }


def _stage_snapshot(store: TaskStore, request: dict[str, object]) -> None:
    stage_world_inputs(store, request)


def _submit(store: TaskStore, request: dict[str, object]) -> Task:
    _stage_snapshot(store, request)
    return store.submit(request)


def test_bridge_status_pages_every_observation_without_truncation(tmp_path: Path) -> None:
    store = _store(tmp_path)
    directory = tmp_path / "task"
    directory.mkdir()
    (directory / "events.jsonl").touch()
    task = Task(
        task_id="task-1",
        request={},
        directory=directory,
        status="succeeded",
        observations=[{"sequence": index} for index in range(501)],
    )

    first = store.response(task, after=0)
    second = store.response(task, after=first["cursor"])

    assert len(first["observations"]) == 500
    assert first["has_more"] is True
    assert first["cursor"] == 500
    assert second["observations"] == [{"sequence": 500}]
    assert second["has_more"] is False
    assert second["cursor"] == 501


def test_bridge_cancels_only_the_submitted_process_group(tmp_path: Path) -> None:
    store = _store(tmp_path)

    task = _submit(store, _request(wait_seconds=30))
    process = task.process
    cancelled = store.cancel(task.task_id)

    assert process is not None
    assert process.poll() is not None
    assert cancelled.status == "cancelled"
    assert cancelled.detail == "Task cancelled by Lodge"


def test_process_group_stop_tolerates_executor_exit_race(monkeypatch) -> None:
    class _ExitedProcess:
        pid = 8123

        def __init__(self) -> None:
            self.wait_timeouts: list[int] = []

        def wait(self, *, timeout: int) -> int:
            self.wait_timeouts.append(timeout)
            return 0

        def poll(self) -> int:
            return 0

    process = _ExitedProcess()

    def exited_before_signal(*_args) -> None:
        raise ProcessLookupError

    monkeypatch.setattr(bridge_process.os, "killpg", exited_before_signal)

    bridge_process.stop_process_group(process)  # type: ignore[arg-type]

    assert process.wait_timeouts == [5]


def test_bridge_retries_executor_that_emits_no_startup_event(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.startup_timeout_seconds = 0.05
    task = _submit(store, _request(wait_seconds=1))
    first_process = task.process

    time.sleep(0.08)
    store.refresh(task)

    assert first_process is not None
    assert first_process.poll() is not None
    assert task.process is not None
    assert task.process.pid != first_process.pid
    assert task.startup_attempts == 2
    assert task.detail == "Starting Isaac executor (attempt 2)"
    store.cancel(task.task_id)


def test_bridge_does_not_treat_partial_event_bytes_as_startup(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.startup_timeout_seconds = 0.05
    task = _submit(store, _request(wait_seconds=1))
    first_process = task.process
    task.events_path.write_bytes(b'{"kind":"progress"')

    time.sleep(0.08)
    store.refresh(task)

    assert first_process is not None
    assert first_process.poll() is not None
    assert task.process is not None
    assert task.process.pid != first_process.pid
    assert task.startup_attempts == 2
    store.cancel(task.task_id)


@pytest.mark.parametrize("stage", ["initializing", "loading"])
def test_bridge_retries_executor_stalled_during_runtime_initialization(
    tmp_path: Path, stage: str
) -> None:
    store = _store(tmp_path)
    store.startup_timeout_seconds = 0.05
    task = _submit(store, _request(wait_seconds=1))
    first_process = task.process
    task.events_path.write_text(
        json.dumps(
            {
                "kind": "progress",
                "stage": stage,
                "detail": "Isaac executor process initialized",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    time.sleep(0.08)
    store.refresh(task)

    assert first_process is not None
    assert first_process.poll() is not None
    assert task.process is not None
    assert task.process.pid != first_process.pid
    assert task.startup_attempts == 2
    store.cancel(task.task_id)


def test_runner_event_writer_acknowledges_process_before_isaac_import(tmp_path: Path) -> None:
    events_path = tmp_path / "events.jsonl"

    EventWriter(events_path)

    assert json.loads(events_path.read_text(encoding="utf-8")) == {
        "kind": "progress",
        "stage": "initializing",
        "detail": "Isaac executor process initialized",
    }


def test_bridge_fails_after_startup_retry_budget_is_exhausted(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.startup_timeout_seconds = 0.05
    store.startup_retry_limit = 0
    task = _submit(store, _request(wait_seconds=1))

    time.sleep(0.08)
    store.refresh(task)

    assert task.process is not None
    assert task.process.poll() is not None
    assert task.status == "failed"
    assert task.error == "Isaac executor produced no startup event after 1 attempt(s)"


def test_bridge_stops_executor_after_runtime_deadline(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.execution_timeout_seconds = 0.05
    task = _submit(store, _request(wait_seconds=30))
    process = task.process

    time.sleep(0.08)
    store.refresh(task)

    assert process is not None
    assert process.poll() is not None
    assert task.status == "failed"
    assert task.stage == "failed"
    assert task.error == "Isaac executor exceeded its configured execution timeout"


def test_bridge_rejects_tasks_without_snapshot_provenance(tmp_path: Path) -> None:
    store = _store(tmp_path)
    request = _request()
    request.pop("world_snapshot")

    with pytest.raises(ValueError, match="world_snapshot must be an object"):
        store.submit(request)


def test_bridge_rejects_snapshot_input_that_does_not_match_provenance(tmp_path: Path) -> None:
    store = _store(tmp_path)
    request = _request()
    _stage_snapshot(store, request)
    inputs = request["input_artifacts"]
    assert isinstance(inputs, list)
    inputs[0]["source_id"] = "88888888-8888-4888-8888-888888888888"

    with pytest.raises(ValueError, match="does not match task provenance"):
        store.submit(request)


def test_bridge_rejects_world_assets_that_do_not_match_snapshot(tmp_path: Path) -> None:
    store = _store(tmp_path)
    request = _request()
    _stage_snapshot(store, request)
    inputs = request["input_artifacts"]
    assert isinstance(inputs, list)
    inputs[1]["source_id"] = "88888888-8888-4888-8888-888888888888"

    with pytest.raises(ValueError, match="asset declaration does not match"):
        store.submit(request)


def test_bridge_routes_only_allowlisted_task_types(tmp_path: Path) -> None:
    store = _store(tmp_path)
    request = _request()
    request["task_type"] = "isaac.unconfigured.task.v1"

    with pytest.raises(
        ValueError,
        match="unsupported external task type: isaac.unconfigured.task.v1",
    ):
        _submit(store, request)


def test_bridge_requires_a_loopback_bind_address() -> None:
    assert validate_bind_host("127.0.0.1") == "127.0.0.1"
    assert validate_bind_host("::1") == "::1"
    assert validate_bind_host("localhost") == "localhost"
    with pytest.raises(ValueError, match="loopback"):
        validate_bind_host("0.0.0.0")


def test_bridge_preserves_virtualenv_launcher_symlink(tmp_path: Path) -> None:
    interpreter = tmp_path / "python-real"
    interpreter.touch()
    launcher = tmp_path / "python"
    launcher.symlink_to(interpreter)

    assert executable_path(launcher) == launcher
    assert executable_path(launcher) != launcher.resolve()


def test_bridge_stages_hash_verified_inputs_and_requires_exact_declaration(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    request = _request()
    _stage_snapshot(store, request)
    task_id = str(request["operation_run_id"])
    content = b"complete observation bundle"
    sha256 = hashlib.sha256(content).hexdigest()
    metadata = store.stage_input(
        task_id=task_id,
        name="observations.zip",
        source=io.BytesIO(content),
        size_bytes=len(content),
        sha256=sha256,
        content_type="application/zip",
    )

    with pytest.raises(ValueError, match="declare every staged input"):
        store.submit(request)

    input_artifacts = request["input_artifacts"]
    assert isinstance(input_artifacts, list)
    input_artifacts.append(
        {
            **metadata,
            "file_id": "99999999-9999-4999-8999-999999999999",
            "filename": "observations.zip",
        }
    )
    task = store.submit(request)
    task.process.wait(timeout=10)  # type: ignore[union-attr]
    completed = store.refresh(task)
    response = store.response(completed, after=0)

    assert (task.directory / "inputs" / "observations.zip").read_bytes() == content
    assert completed.status == "succeeded"
    assert completed.result["verified_input_artifacts"] == [
        "world_snapshot.json",
        "world_assets.tar",
        "observations.zip",
    ]
    assert response["status"] == "succeeded"
    source, output = store.output_artifacts.open_completed(
        store.get(task_id), name="reconstruction.json"
    )
    with source:
        payload = source.read()
    assert len(payload) == output["size_bytes"]
    assert hashlib.sha256(payload).hexdigest() == output["sha256"]


def test_bridge_rejects_corrupted_declared_output(tmp_path: Path) -> None:
    store = _store(tmp_path)
    task = _submit(store, _request())
    task.process.wait(timeout=10)  # type: ignore[union-attr]
    store.refresh(task)
    (task.directory / "outputs" / "reconstruction.json").write_bytes(b"corrupted")

    response = store.response(task, after=0)

    assert response["status"] == "failed"
    assert "do not match" in response["error"]


def test_bridge_waits_for_executor_exit_before_serving_outputs(tmp_path: Path) -> None:
    store = _store(tmp_path)
    task = _submit(store, _request(post_result_wait_seconds=1))
    deadline = time.monotonic() + 5
    while task.status != "succeeded" and time.monotonic() < deadline:
        time.sleep(0.01)
        store.refresh(task)

    assert store.response(task, after=0)["status"] == "running"
    with pytest.raises(ValueError, match="unavailable"):
        store.output_artifacts.open_completed(task, name="reconstruction.json")
    task.process.wait(timeout=5)  # type: ignore[union-attr]
    assert store.response(task, after=0)["status"] == "succeeded"


def test_bridge_rejects_symlinked_outputs(tmp_path: Path) -> None:
    store = _store(tmp_path)
    task = _submit(store, _request())
    task.process.wait(timeout=10)  # type: ignore[union-attr]
    store.refresh(task)
    output = task.directory / "outputs" / "reconstruction.json"
    external = tmp_path / "external.json"
    external.write_bytes(output.read_bytes())
    output.unlink()
    output.symlink_to(external)

    response = store.response(task, after=0)

    assert response["status"] == "failed"
    assert "escapes" in response["error"]


def test_bridge_input_upload_is_idempotent_but_rejects_changed_content(tmp_path: Path) -> None:
    store = _store(tmp_path)
    task_id = "11111111-1111-4111-8111-111111111111"
    content = b"same bytes"
    sha256 = hashlib.sha256(content).hexdigest()
    first = store.stage_input(
        task_id=task_id,
        name="scan.glb",
        source=io.BytesIO(content),
        size_bytes=len(content),
        sha256=sha256,
        content_type="model/gltf-binary",
    )
    second = store.stage_input(
        task_id=task_id,
        name="scan.glb",
        source=io.BytesIO(content),
        size_bytes=len(content),
        sha256=sha256,
        content_type="model/gltf-binary",
    )

    assert second == first
    staged = tmp_path / "state" / task_id / "inputs" / "scan.glb"
    staged.write_bytes(b"corrupted!")
    with pytest.raises(ValueError, match="different content"):
        store.stage_input(
            task_id=task_id,
            name="scan.glb",
            source=io.BytesIO(content),
            size_bytes=len(content),
            sha256=sha256,
            content_type="model/gltf-binary",
        )
    with pytest.raises(ValueError, match="different content"):
        store.stage_input(
            task_id=task_id,
            name="scan.glb",
            source=io.BytesIO(b"changed"),
            size_bytes=7,
            sha256=hashlib.sha256(b"changed").hexdigest(),
            content_type="model/gltf-binary",
        )
