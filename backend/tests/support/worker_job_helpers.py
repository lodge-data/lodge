"""Isolated host-native Redis for worker-loop integration checks."""

import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
import redis
from dramatiq.brokers.redis import RedisBroker
from dramatiq.middleware import Retries


@pytest.fixture
def client():
    executable = shutil.which("redis-server")
    if executable is None:
        pytest.skip("requires host-native redis-server")
    with tempfile.TemporaryDirectory(prefix="lodge-job-", dir="/tmp") as directory:
        socket = Path(directory) / "redis.sock"
        process = subprocess.Popen(
            [
                executable,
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
        connection = redis.Redis(unix_socket_path=str(socket))
        try:
            deadline = time.monotonic() + 3
            while not socket.exists():
                assert process.poll() is None
                assert time.monotonic() < deadline
                time.sleep(0.01)
            yield connection
        finally:
            connection.close()
            process.terminate()
            process.wait(timeout=3)


def broker_for(client, namespace):
    return RedisBroker(client=client, namespace=namespace, middleware=[Retries(max_retries=0)])
