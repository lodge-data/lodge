from __future__ import annotations

import fakeredis

import backend.core.ops.queue_admission as queue_admission
from backend.core.ops.queue_admission import (
    acquire_rollout_pause,
    pause_key,
    renew_rollout_pause,
)


class _ScriptRedis(fakeredis.FakeRedis):
    def eval(self, script: str, numkeys: int, *keys_and_args: object) -> int:
        key = keys_and_args[0]
        args = keys_and_args[numkeys:]
        if self.get(key) != str(args[0]).encode():
            return 0
        return int(self.expire(key, int(args[1])))


def test_pause_renewal_is_owner_scoped() -> None:
    client = _ScriptRedis()
    assert acquire_rollout_pause(client, fence="batch", token="deploy-a", ttl_seconds=10)

    assert not renew_rollout_pause(
        client,
        fence="batch",
        token="deploy-b",
        ttl_seconds=60,
    )
    assert client.ttl(pause_key("batch")) <= 10
    assert renew_rollout_pause(
        client,
        fence="batch",
        token="deploy-a",
        ttl_seconds=60,
    )
    assert client.ttl(pause_key("batch")) > 10


def test_renew_cli_fails_closed_after_owner_changes(monkeypatch, capsys) -> None:
    client = _ScriptRedis()
    monkeypatch.setattr(queue_admission, "_redis_client", lambda: client)
    assert acquire_rollout_pause(client, fence="batch", token="deploy-a", ttl_seconds=10)

    assert queue_admission.main(["renew", "--fence", "batch", "--token", "deploy-a"]) == 0
    assert client.ttl(pause_key("batch")) > 10
    client.set(pause_key("batch"), "deploy-b", ex=10)
    assert queue_admission.main(["renew", "--fence", "batch", "--token", "deploy-a"]) == 2
    assert "ownership lost" in capsys.readouterr().err


def test_rollout_pause_public_api_exports_owner_renewal() -> None:
    assert "renew_rollout_pause" in queue_admission.__all__
