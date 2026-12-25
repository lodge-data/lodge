from __future__ import annotations

import threading
from unittest.mock import Mock

import dramatiq
import fakeredis
import pytest
from dramatiq import Message
from dramatiq.broker import MessageProxy
from dramatiq.middleware import Retries, Shutdown, SkipMessage, TimeLimitExceeded

from backend.core.ops import queue_admission
from backend.core.ops.queue_admission import (
    MessageAdmissionDecision,
    acquire_message_admission,
    acquire_rollout_pause,
    admitted_key,
    fleet_is_clear,
    message_admission_decision,
    pause_key,
    release_message_admission,
    release_rollout_pause,
    renew_message_admission,
    restore_message_admission,
)
from backend.workers.rollout_admission import RolloutAdmissionMiddleware


class _ScriptRedis(fakeredis.FakeRedis):
    """Minimal Lua behavior for unit tests; the local Redis stress test covers EVAL."""

    def eval(self, script: str, numkeys: int, *keys_and_args: object) -> int:
        keys = keys_and_args[:numkeys]
        args = keys_and_args[numkeys:]
        if numkeys == 2:
            if self.exists(keys[1]):
                return -1
            if self.exists(keys[0]):
                return 0
            self.set(keys[1], args[0], ex=int(args[1]))
            return 1
        expected = str(args[0]).encode()
        if self.get(keys[0]) != expected:
            return 0
        if "expire" in script:
            return int(self.expire(keys[0], int(args[1])))
        return int(self.delete(keys[0]))


def test_pause_and_message_admission_are_atomic() -> None:
    client = _ScriptRedis()

    assert acquire_message_admission(
        client,
        fence="batch",
        admission_id="message-1",
        token="worker-a",
    )
    assert acquire_rollout_pause(client, fence="batch", token="deploy-a")
    assert not acquire_message_admission(
        client,
        fence="batch",
        admission_id="message-2",
        token="worker-b",
    )
    assert client.get(admitted_key("batch", "message-1")) == b"worker-a"
    assert client.get(admitted_key("batch", "message-2")) is None


def test_only_the_owner_can_renew_or_release_a_lease() -> None:
    client = _ScriptRedis()
    assert acquire_message_admission(
        client,
        fence="batch",
        admission_id="message-1",
        token="worker-a",
    )

    assert not renew_message_admission(
        client,
        fence="batch",
        admission_id="message-1",
        token="worker-b",
    )
    assert not release_message_admission(
        client,
        fence="batch",
        admission_id="message-1",
        token="worker-b",
    )
    assert release_message_admission(
        client,
        fence="batch",
        admission_id="message-1",
        token="worker-a",
    )


def test_expired_active_admission_can_be_restored() -> None:
    client = _ScriptRedis()
    key = admitted_key("batch", "message-1")

    assert restore_message_admission(
        client,
        fence="batch",
        admission_id="message-1",
        token="worker-a",
    )
    client.delete(key)
    assert restore_message_admission(
        client,
        fence="batch",
        admission_id="message-1",
        token="worker-a",
    )
    assert client.get(key) == b"worker-a"


def test_pause_release_is_owner_scoped() -> None:
    client = _ScriptRedis()
    assert acquire_rollout_pause(client, fence="batch", token="deploy-a")
    assert not release_rollout_pause(client, fence="batch", token="deploy-b")
    assert client.get(pause_key("batch")) == b"deploy-a"
    assert release_rollout_pause(client, fence="batch", token="deploy-a")


def test_fleet_clear_check_covers_jobs_and_admitted_messages() -> None:
    client = _ScriptRedis()
    assert fleet_is_clear(client, fence="batch")

    client.set("job:active:run-1", "worker", ex=90)
    assert not fleet_is_clear(client, fence="batch")
    assert fleet_is_clear(client, fence="batch", include_jobs=False)
    client.delete("job:active:run-1")

    client.set(admitted_key("batch", "message-1"), "worker", ex=90)
    assert not fleet_is_clear(client, fence="batch")
    assert not fleet_is_clear(client, fence="batch", include_jobs=False)


def test_admissions_only_cli_checks_the_selected_worker_fence(monkeypatch) -> None:
    client = _ScriptRedis()
    monkeypatch.setattr(queue_admission, "_redis_client", lambda: client)
    client.set("job:active:unrelated", "worker", ex=90)
    assert queue_admission.main(["check-clear", "--fence", "warm", "--admissions-only"]) == 0
    client.set(admitted_key("warm", "message-1"), "worker", ex=90)
    assert queue_admission.main(["check-clear", "--fence", "warm", "--admissions-only"]) == 3


@pytest.mark.parametrize(
    "queue_name",
    [
        "asset_graph",
        "connectors",
        "entity_resolution",
        "modeling",
        "ontology_extraction",
        "tabular_materialization",
    ],
)
def test_middleware_holds_paused_message_until_it_can_be_admitted(
    monkeypatch,
    queue_name: str,
) -> None:
    decide = Mock(
        side_effect=[
            MessageAdmissionDecision.PAUSED,
            MessageAdmissionDecision.PAUSED,
            MessageAdmissionDecision.ADMITTED,
        ]
    )
    monkeypatch.setattr("backend.workers.rollout_admission.message_admission_decision", decide)
    thread = Mock()
    monkeypatch.setattr(
        "backend.workers.rollout_admission.threading.Thread",
        lambda **_kwargs: thread,
    )

    middleware = RolloutAdmissionMiddleware(fence="batch", retry_seconds=0)
    broker = Mock(client=object())
    message = Message(
        queue_name=queue_name,
        actor_name="materialize",
        args=(),
        kwargs={},
        options={"redis_message_id": "redis-1", "retries": 2},
    )

    middleware.before_process_message(broker, message)

    assert decide.call_count == 3
    assert not broker.do_requeue.called
    assert not broker.enqueue.called
    assert message.options["retries"] == 2
    thread.start.assert_called_once_with()


@pytest.mark.parametrize("interrupt_type", [Shutdown, TimeLimitExceeded])
def test_connector_message_interrupted_while_paused_requeues_without_retry_exhaustion(
    monkeypatch,
    interrupt_type: type[BaseException],
) -> None:
    from backend.workers.ingest import process_connector_sync

    decide = Mock(return_value=MessageAdmissionDecision.PAUSED)
    monkeypatch.setattr(
        "backend.workers.rollout_admission.message_admission_decision",
        decide,
    )
    middleware = RolloutAdmissionMiddleware(fence="batch")
    monkeypatch.setattr(middleware._shutdown, "wait", Mock(side_effect=interrupt_type()))
    broker = Mock(client=object())
    broker.get_actor.return_value = process_connector_sync
    message = MessageProxy(
        Message(
            queue_name="connectors",
            actor_name="process_connector_sync",
            args=("job-1", "connector-1"),
            kwargs={},
            options={"redis_message_id": "a0000001", "retries": 0},
        )
    )

    with pytest.raises(SkipMessage):
        middleware.before_process_message(broker, message)
    middleware.after_skip_message(broker, message)

    broker.do_requeue.assert_called_once_with("connectors", "a0000001")
    assert message.options["retries"] == 0
    assert not message.failed

    # This is the production failure if the interrupt escapes admission: the
    # connector actor has max_retries=0, so Dramatiq immediately DLQs it.
    escaped = MessageProxy(
        Message(
            queue_name="connectors",
            actor_name="process_connector_sync",
            args=("job-1", "connector-1"),
            kwargs={},
            options={"redis_message_id": "escaped", "retries": 0},
        )
    )
    Retries().after_process_message(broker, escaped, exception=interrupt_type())
    assert escaped.failed


def test_shutdown_retries_original_id_requeue_until_redis_recovers(monkeypatch) -> None:
    monkeypatch.setattr(
        "backend.workers.rollout_admission.message_admission_decision",
        Mock(return_value=MessageAdmissionDecision.PAUSED),
    )
    broker = Mock(client=object())
    broker.do_requeue.side_effect = [RuntimeError("redis unavailable"), None]
    message = Message(
        queue_name="connectors",
        actor_name="process_connector_sync",
        args=("job-1", "connector-1"),
        kwargs={},
        options={"redis_message_id": "a0000001", "retries": 0},
    )

    middleware = RolloutAdmissionMiddleware(fence="batch", retry_seconds=0)
    monkeypatch.setattr(middleware._shutdown, "wait", Mock(side_effect=[Shutdown(), False]))
    with pytest.raises(SkipMessage):
        middleware.before_process_message(broker, message)

    assert broker.do_requeue.call_count == 2
    assert [entry.args for entry in broker.do_requeue.call_args_list] == [
        ("connectors", "a0000001"),
        ("connectors", "a0000001"),
    ]
    assert message.options["retries"] == 0


def test_worker_shutdown_wakes_paused_actor_without_notify_shutdown(monkeypatch) -> None:
    invoked: list[str] = []

    @dramatiq.actor(queue_name="asset_graph", max_retries=0)
    def actor_without_shutdown_notification() -> None:
        invoked.append("called")

    assert not actor_without_shutdown_notification.options.get("notify_shutdown", False)
    waiting = threading.Event()

    def paused_decision(*_args, **_kwargs) -> MessageAdmissionDecision:
        waiting.set()
        return MessageAdmissionDecision.PAUSED

    monkeypatch.setattr(
        "backend.workers.rollout_admission.message_admission_decision",
        paused_decision,
    )
    middleware = RolloutAdmissionMiddleware(fence="batch", retry_seconds=60)
    broker = Mock(client=object())
    message = Message(
        queue_name="asset_graph",
        actor_name=actor_without_shutdown_notification.actor_name,
        args=(),
        kwargs={},
        options={"redis_message_id": "redis-no-notify", "retries": 0},
    )
    outcome: list[str] = []

    def process() -> None:
        try:
            middleware.before_process_message(broker, message)
        except SkipMessage:
            outcome.append("skipped")
        else:
            actor_without_shutdown_notification.fn()

    thread = threading.Thread(target=process, daemon=True)
    thread.start()
    assert waiting.wait(timeout=1)

    middleware.before_worker_shutdown(broker, Mock())
    thread.join(timeout=1)

    assert not thread.is_alive()
    assert outcome == ["skipped"]
    assert invoked == []
    broker.do_requeue.assert_called_once_with("asset_graph", "redis-no-notify")
    assert message.options["retries"] == 0


def test_middleware_registers_and_releases_admitted_message(monkeypatch) -> None:
    decide = Mock(return_value=MessageAdmissionDecision.ADMITTED)
    release = Mock(return_value=True)
    monkeypatch.setattr("backend.workers.rollout_admission.message_admission_decision", decide)
    monkeypatch.setattr("backend.workers.rollout_admission.release_message_admission", release)
    monkeypatch.setattr("backend.workers.rollout_admission.time.sleep", lambda _seconds: None)
    thread = Mock()
    monkeypatch.setattr(
        "backend.workers.rollout_admission.threading.Thread",
        lambda **_kwargs: thread,
    )

    middleware = RolloutAdmissionMiddleware(fence="batch")
    broker = Mock(client=object())
    message = Message(
        queue_name="tabular_materialization",
        actor_name="materialize",
        args=(),
        kwargs={},
        options={"redis_message_id": "redis-1"},
    )

    middleware.before_process_message(broker, message)
    assert decide.call_count == 1
    thread.start.assert_called_once_with()
    assert not broker.enqueue.called

    middleware.after_process_message(broker, message)
    release.assert_called_once()


def test_duplicate_delivery_cannot_replace_or_release_the_live_admission(monkeypatch) -> None:
    client = _ScriptRedis()
    broker = Mock(client=client)
    monkeypatch.setattr("backend.workers.rollout_admission.time.sleep", lambda _seconds: None)
    thread = Mock()
    monkeypatch.setattr(
        "backend.workers.rollout_admission.threading.Thread",
        lambda **_kwargs: thread,
    )
    middleware = RolloutAdmissionMiddleware(fence="batch")
    message = Message(
        queue_name="entity_resolution",
        actor_name="resolve",
        args=(),
        kwargs={},
        options={"redis_message_id": "redis-duplicate"},
    )

    middleware.before_process_message(broker, message)
    original_token = client.get(admitted_key("batch", "redis-duplicate"))
    duplicates = [
        Message(
            queue_name="entity_resolution",
            actor_name="resolve",
            args=(),
            kwargs={},
            options={"redis_message_id": "redis-duplicate"},
        )
        for _ in range(2)
    ]

    for duplicate in duplicates:
        with pytest.raises(SkipMessage):
            middleware.before_process_message(broker, duplicate)
    for duplicate in duplicates:
        middleware.after_skip_message(broker, duplicate)

    assert client.get(admitted_key("batch", "redis-duplicate")) == original_token
    middleware.after_process_message(broker, message)
    assert client.get(admitted_key("batch", "redis-duplicate")) is None


def test_pause_release_admits_exactly_one_of_two_waiting_deliveries(monkeypatch) -> None:
    client = _ScriptRedis()
    assert acquire_rollout_pause(client, fence="batch", token="deploy-a")
    paused_attempts = 0
    both_waiting = threading.Event()
    attempts_lock = threading.Lock()

    def tracked_decision(*args, **kwargs) -> MessageAdmissionDecision:
        nonlocal paused_attempts
        decision = message_admission_decision(*args, **kwargs)
        if decision is MessageAdmissionDecision.PAUSED:
            with attempts_lock:
                paused_attempts += 1
                if paused_attempts >= 2:
                    both_waiting.set()
        return decision

    monkeypatch.setattr(
        "backend.workers.rollout_admission.message_admission_decision",
        tracked_decision,
    )
    middleware = RolloutAdmissionMiddleware(fence="batch", retry_seconds=0.001)
    monkeypatch.setattr(middleware, "_refresh", Mock())
    broker = Mock(client=client)
    messages = [
        Message(
            queue_name="connectors",
            actor_name="process_connector_sync",
            args=("job-1", "connector-1"),
            kwargs={},
            options={"redis_message_id": "same-delivery"},
        )
        for _ in range(2)
    ]
    outcomes: list[tuple[str, Message]] = []

    def attempt(message: Message) -> None:
        try:
            middleware.before_process_message(broker, message)
        except SkipMessage:
            outcomes.append(("skipped", message))
        else:
            outcomes.append(("admitted", message))

    threads = [threading.Thread(target=attempt, args=(message,)) for message in messages]
    for thread in threads:
        thread.start()
    assert both_waiting.wait(timeout=1)
    assert not broker.do_requeue.called

    assert release_rollout_pause(client, fence="batch", token="deploy-a")
    for thread in threads:
        thread.join(timeout=1)
        assert not thread.is_alive()

    assert sorted(outcome for outcome, _message in outcomes) == ["admitted", "skipped"]
    admitted_message = next(message for outcome, message in outcomes if outcome == "admitted")
    skipped_message = next(message for outcome, message in outcomes if outcome == "skipped")
    middleware.after_skip_message(broker, skipped_message)
    middleware.after_process_message(broker, admitted_message)
    broker.do_requeue.assert_called_once_with("connectors", "same-delivery")
    assert client.get(admitted_key("batch", "same-delivery")) is None


def test_duplicate_classification_is_atomic_with_rollout_pause(monkeypatch) -> None:
    client = _ScriptRedis()
    admission_id = "duplicate-during-pause"
    assert (
        message_admission_decision(
            client,
            fence="batch",
            admission_id=admission_id,
            token="original-owner",
        )
        is MessageAdmissionDecision.ADMITTED
    )
    assert acquire_rollout_pause(client, fence="batch", token="deploy-a")
    classifications = 0

    def classify_then_finish_original(*args, **kwargs) -> MessageAdmissionDecision:
        nonlocal classifications
        decision = message_admission_decision(*args, **kwargs)
        if classifications == 0:
            assert decision is MessageAdmissionDecision.DUPLICATE
            assert release_message_admission(
                client,
                fence="batch",
                admission_id=admission_id,
                token="original-owner",
            )
            assert release_rollout_pause(client, fence="batch", token="deploy-a")
        classifications += 1
        return decision

    monkeypatch.setattr(
        "backend.workers.rollout_admission.message_admission_decision",
        classify_then_finish_original,
    )
    broker = Mock(client=client)
    message = Message(
        queue_name="connectors",
        actor_name="process_connector_sync",
        args=("job-1", "connector-1"),
        kwargs={},
        options={"redis_message_id": admission_id, "retries": 0},
    )

    with pytest.raises(SkipMessage):
        RolloutAdmissionMiddleware(fence="batch", retry_seconds=0).before_process_message(
            broker,
            message,
        )

    broker.do_requeue.assert_called_once_with("connectors", admission_id)
    assert message.options["retries"] == 0
    assert client.get(admitted_key("batch", admission_id)) is None
