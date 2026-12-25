import asyncio
import json
import pickle
import socket
import sys
import uuid
from pathlib import Path

import pytest
import redis.asyncio as redis

from backend.core.agent.supervised_reads import process_admission as admission
from backend.tests.support.spreadsheet_process_fixtures import redis_url as redis_url


@pytest.mark.asyncio
async def test_second_local_reader_is_refused_before_it_starts(redis_url, monkeypatch):
    monkeypatch.setattr(admission, "_REPLICA_LIMIT", 20, raising=False)
    async with admission.reader_slot(uuid.uuid4(), uuid.uuid4(), watchdog_seconds=5):
        with pytest.raises(admission.ReaderBusy):
            async with admission.reader_slot(uuid.uuid4(), uuid.uuid4(), watchdog_seconds=5):
                pass


@pytest.mark.asyncio
async def test_replica_limit_is_shared_across_worker_processes(redis_url, monkeypatch):
    for setting in (
        "_LOCAL_LIMIT",
        "_GLOBAL_LIMIT",
        "_TENANT_SAFETY_LIMIT",
        "_TENANT_LIMIT",
        "_PROJECT_LIMIT",
    ):
        monkeypatch.setattr(admission, setting, 20)
    monkeypatch.setattr(socket, "gethostname", lambda: "replica-a")
    async with admission.reader_slot(uuid.uuid4(), uuid.uuid4(), watchdog_seconds=5):
        with pytest.raises(admission.ReaderBusy):
            async with admission.reader_slot(uuid.uuid4(), uuid.uuid4(), watchdog_seconds=5):
                pass
        monkeypatch.setattr(socket, "gethostname", lambda: "replica-b")
        async with admission.reader_slot(uuid.uuid4(), uuid.uuid4(), watchdog_seconds=5):
            pass


@pytest.mark.asyncio
async def test_replica_limit_blocks_a_reader_in_another_process(redis_url):
    script = """
import asyncio, sys, uuid
from backend.config import settings
from backend.core.agent.supervised_reads.process_admission import ReaderBusy, reader_slot
settings.redis_url = sys.argv[1]
async def run():
    try:
        async with reader_slot(uuid.uuid4(), uuid.uuid4(), watchdog_seconds=5):
            print('admitted')
    except ReaderBusy:
        print('busy')
asyncio.run(run())
"""
    async with admission.reader_slot(uuid.uuid4(), uuid.uuid4(), watchdog_seconds=5):
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            script,
            redis_url,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=20)
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        assert process.returncode == 0, stderr.decode()
        assert stdout.strip() == b"busy"


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["empty", "error"])
async def test_missing_replica_identity_refuses_without_leaking_capacity(monkeypatch, missing):
    def hostname():
        if missing == "error":
            raise OSError("hostname unavailable")
        return ""

    monkeypatch.setattr(socket, "gethostname", hostname)

    def connect(*_args, **_kwargs):
        pytest.fail("reader contacted Redis without a replica identity")

    monkeypatch.setattr(admission.redis, "from_url", connect)
    with pytest.raises(admission.ReaderBusy, match="unavailable"):
        async with admission.reader_slot(uuid.uuid4(), uuid.uuid4(), watchdog_seconds=5):
            pytest.fail("reader started without a replica identity")
    assert admission._local_in_flight == 0


@pytest.mark.asyncio
async def test_project_limit_is_atomic_and_slots_are_released(redis_url, monkeypatch):
    monkeypatch.setattr(admission, "_LOCAL_LIMIT", 20)
    monkeypatch.setattr(admission, "_REPLICA_LIMIT", 20)
    tenant, project = uuid.uuid4(), uuid.uuid4()
    async with admission.reader_slot(tenant, project, watchdog_seconds=5):
        async with admission.reader_slot(tenant, project, watchdog_seconds=5):
            with pytest.raises(admission.ReaderBusy):
                async with admission.reader_slot(tenant, project, watchdog_seconds=5):
                    pass
    client = redis.from_url(redis_url)
    try:
        for key in await client.keys("lodge:spreadsheet-reader:*"):
            assert await client.zcard(key) == 0
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_tenant_limit_across_projects(redis_url, monkeypatch):
    monkeypatch.setattr(admission, "_LOCAL_LIMIT", 20)
    monkeypatch.setattr(admission, "_REPLICA_LIMIT", 20)
    monkeypatch.setattr(admission, "_GLOBAL_LIMIT", 20)
    monkeypatch.setattr(admission, "_TENANT_SAFETY_LIMIT", 20)
    monkeypatch.setattr(admission, "_TENANT_LIMIT", 1)
    tenant = uuid.uuid4()
    async with admission.reader_slot(tenant, uuid.uuid4(), watchdog_seconds=5):
        with pytest.raises(admission.ReaderBusy):
            async with admission.reader_slot(tenant, uuid.uuid4(), watchdog_seconds=5):
                pass
        async with admission.reader_slot(uuid.uuid4(), uuid.uuid4(), watchdog_seconds=5):
            pass


@pytest.mark.asyncio
async def test_global_limit_and_local_limit(redis_url, monkeypatch):
    monkeypatch.setattr(admission, "_LOCAL_LIMIT", 20)
    monkeypatch.setattr(admission, "_REPLICA_LIMIT", 20)
    monkeypatch.setattr(admission, "_GLOBAL_LIMIT", 1)
    async with admission.reader_slot(uuid.uuid4(), uuid.uuid4(), watchdog_seconds=5):
        with pytest.raises(admission.ReaderBusy):
            async with admission.reader_slot(uuid.uuid4(), uuid.uuid4(), watchdog_seconds=5):
                pass
    monkeypatch.setattr(admission, "_LOCAL_LIMIT", 1)
    monkeypatch.setattr(admission, "_GLOBAL_LIMIT", 20)
    async with admission.reader_slot(uuid.uuid4(), uuid.uuid4(), watchdog_seconds=5):
        with pytest.raises(admission.ReaderBusy):
            async with admission.reader_slot(uuid.uuid4(), uuid.uuid4(), watchdog_seconds=5):
                pass


@pytest.mark.asyncio
async def test_tenant_safety_limit_does_not_depend_on_caller_tenant(redis_url, monkeypatch):
    monkeypatch.setattr(admission, "_LOCAL_LIMIT", 20)
    monkeypatch.setattr(admission, "_REPLICA_LIMIT", 20)
    monkeypatch.setattr(admission, "_GLOBAL_LIMIT", 20)
    monkeypatch.setattr(admission, "_TENANT_LIMIT", 20)
    monkeypatch.setattr(admission, "_TENANT_SAFETY_LIMIT", 1)
    async with admission.reader_slot(uuid.uuid4(), uuid.uuid4(), watchdog_seconds=5):
        with pytest.raises(admission.ReaderBusy):
            async with admission.reader_slot(uuid.uuid4(), uuid.uuid4(), watchdog_seconds=5):
                pass


@pytest.mark.asyncio
async def test_redis_failure_refuses_work_and_releases_local_capacity(tmp_path, monkeypatch):
    monkeypatch.setattr(admission.settings, "redis_url", f"unix://{tmp_path / 'missing.sock'}")
    with pytest.raises(admission.ReaderBusy, match="unavailable"):
        async with admission.reader_slot(uuid.uuid4(), uuid.uuid4(), watchdog_seconds=5):
            pass
    assert admission._local_in_flight == 0


@pytest.mark.asyncio
async def test_cancellation_releases_slot(redis_url):
    entered = asyncio.Event()
    tenant, project = uuid.uuid4(), uuid.uuid4()

    async def held():
        async with admission.reader_slot(tenant, project, watchdog_seconds=5):
            entered.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(held())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert admission._local_in_flight == 0
    client = redis.from_url(redis_url)
    try:
        for key in await client.keys("lodge:spreadsheet-reader:*"):
            assert await client.zcard(key) == 0
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_expired_lease_cannot_start_a_reader(redis_url):
    from backend.core.agent.supervised_reads.process_runner import run_reader_process

    tenant, project = uuid.uuid4(), uuid.uuid4()
    async with admission.reader_slot(tenant, project, watchdog_seconds=5) as lease:
        client = redis.from_url(redis_url)
        try:
            await client.delete(*lease.keys)
        finally:
            await client.aclose()
        header = json.dumps(
            {
                "token": lease.token,
                "keys": lease.keys,
                "ttl_ms": lease.ttl_ms,
                "redis_url": redis_url,
            }
        ).encode()
        entry = Path(admission.__file__).with_name("reader_entry.py")
        response = await run_reader_process(
            str(entry),
            len(header).to_bytes(4, "big") + header + pickle.dumps({}),
            timeout_seconds=5,
            max_response_bytes=1024,
            script=True,
        )
        assert "admission expired" in pickle.loads(response)["result"]["error"]


@pytest.mark.asyncio
async def test_reader_startup_error_does_not_expose_configuration(redis_url):
    from backend.core.agent.supervised_reads.process_runner import run_reader_process

    async with admission.reader_slot(uuid.uuid4(), uuid.uuid4(), watchdog_seconds=15) as lease:
        header = json.dumps(
            {
                "token": lease.token,
                "keys": lease.keys,
                "ttl_ms": lease.ttl_ms,
                "redis_url": redis_url,
            }
        ).encode()
        payload = {
            "settings": {},
            "database_url": "invalid-sensitive-configuration",
            "application_name": f"lodge-sql-{lease.token}",
        }
        entry = Path(admission.__file__).with_name("reader_entry.py")
        response = await run_reader_process(
            str(entry),
            len(header).to_bytes(4, "big") + header + pickle.dumps(payload),
            timeout_seconds=15,
            max_response_bytes=1024,
            script=True,
        )
        assert pickle.loads(response)["result"]["error"] == "Reader could not complete the request."
        assert b"invalid-sensitive-configuration" not in response
