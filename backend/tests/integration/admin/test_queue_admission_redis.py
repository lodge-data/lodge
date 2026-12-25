from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import redis

from backend.core.ops.queue_admission import (
    MessageAdmissionDecision,
    acquire_rollout_pause,
    message_admission_decision,
    pause_key,
    release_message_admission,
    renew_rollout_pause,
)

_ROOT = Path(__file__).parents[4]


@pytest.fixture
def redis_server() -> Iterator[redis.Redis]:
    executable = shutil.which("redis-server")
    if executable is None:
        pytest.skip("redis-server is required for the Lua admission contract")
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = int(reservation.getsockname()[1])
    process = subprocess.Popen(  # noqa: S603 - fixed local test executable and arguments
        [
            executable,
            "--bind",
            "127.0.0.1",
            "--port",
            str(port),
            "--save",
            "",
            "--appendonly",
            "no",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    client = redis.Redis(host="127.0.0.1", port=port)
    try:
        for _ in range(100):
            try:
                if client.ping():
                    break
            except redis.ConnectionError:
                time.sleep(0.01)
        else:
            pytest.fail("redis-server did not start")
        yield client
    finally:
        client.close()
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)


def test_lua_classifies_duplicate_before_concurrent_rollout_pause(
    redis_server: redis.Redis,
) -> None:
    admission_id = "duplicate-during-pause"
    assert (
        message_admission_decision(
            redis_server,
            fence="batch",
            admission_id=admission_id,
            token="original-owner",
        )
        is MessageAdmissionDecision.ADMITTED
    )
    assert acquire_rollout_pause(redis_server, fence="batch", token="deploy-a")

    assert (
        message_admission_decision(
            redis_server,
            fence="batch",
            admission_id=admission_id,
            token="duplicate-owner",
        )
        is MessageAdmissionDecision.DUPLICATE
    )
    assert release_message_admission(
        redis_server,
        fence="batch",
        admission_id=admission_id,
        token="original-owner",
    )
    assert (
        message_admission_decision(
            redis_server,
            fence="batch",
            admission_id=admission_id,
            token="new-delivery",
        )
        is MessageAdmissionDecision.PAUSED
    )


def test_lua_renews_only_the_current_rollout_pause_owner(redis_server: redis.Redis) -> None:
    assert acquire_rollout_pause(
        redis_server,
        fence="batch",
        token="deploy-a",
        ttl_seconds=10,
    )

    assert not renew_rollout_pause(
        redis_server,
        fence="batch",
        token="deploy-b",
        ttl_seconds=60,
    )
    assert redis_server.ttl(pause_key("batch")) <= 10
    assert renew_rollout_pause(
        redis_server,
        fence="batch",
        token="deploy-a",
        ttl_seconds=60,
    )
    assert redis_server.ttl(pause_key("batch")) > 10


def test_shell_renewer_uses_the_canonical_pause_key(redis_server: redis.Redis) -> None:
    port = int(redis_server.connection_pool.connection_kwargs["port"])
    harness = r"""
set -euo pipefail
REPO=$1
WORKER_ADMISSION_RENEW_INTERVAL_SECONDS=0.02
admission() {
  "$PYTHON_BIN" -m backend.core.ops.queue_admission "$1" \
    --fence lodge-batch-workers --token "$2"
}
source "$REPO/scripts/lib/worker-admission-renewal.sh"
admission acquire deploy-a
start_worker_admission_renewer admission deploy-a
sleep 0.06
check_worker_admission_renewer admission deploy-a
stop_worker_admission_renewer
"""
    env = {
        **os.environ,
        "LODGE_REDIS_URL": f"redis://127.0.0.1:{port}/0",
        "PYTHON_BIN": sys.executable,
        "PYTHONPATH": str(_ROOT),
    }

    subprocess.run(
        ["bash", "-c", harness, "renew-test", str(_ROOT)],
        check=True,
        env=env,
        capture_output=True,
        text=True,
    )

    assert redis_server.get(pause_key("lodge-batch-workers")) == b"deploy-a"
    assert redis_server.ttl(pause_key("lodge-batch-workers")) > 3500
    assert redis_server.exists("worker:admission:pause") == 0
