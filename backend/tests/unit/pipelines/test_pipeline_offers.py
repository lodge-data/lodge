"""One outstanding advance offer per managed-pipeline run."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import fakeredis
import pytest

import backend.workers.managed_pipelines as pipeline_worker
from backend.workers.pipeline_offers import (
    OFFER_OPTION,
    OFFER_TTL_SECONDS,
    PipelineOfferMiddleware,
    offer_key,
    record_offer,
    runs_with_outstanding_offers,
)


def _delivery(run_id: uuid.UUID, token: str | None) -> Any:
    options = {} if token is None else {OFFER_OPTION: token}
    return SimpleNamespace(args=(str(run_id), None, None), options=options)


def _offered(redis_client: fakeredis.FakeRedis, token: str, *, ttl: int) -> uuid.UUID:
    run_id = uuid.uuid4()
    redis_client.set(offer_key(run_id), token, ex=ttl)
    return run_id


def test_every_send_records_its_token_before_sending(
    redis_client: fakeredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id = uuid.uuid4()
    recorded_at_send: list[bytes | None] = []
    sent: list[dict[str, Any]] = []

    def send(**options: Any) -> None:
        recorded_at_send.append(redis_client.get(offer_key(run_id)))
        sent.append(options)

    monkeypatch.setattr(pipeline_worker.advance_managed_pipeline_run, "send_with_options", send)

    pipeline_worker.enqueue_managed_pipeline_advance(
        run_id=run_id, tenant_id=None, project_branch_id=uuid.uuid4(), delay_seconds=15
    )

    [options] = sent
    assert options["delay"] == 15_000
    assert options["args"][0] == str(run_id)
    assert recorded_at_send == [options[OFFER_OPTION].encode()]
    assert 0 < redis_client.ttl(offer_key(run_id)) <= OFFER_TTL_SECONDS


def test_a_deferred_delivery_keeps_its_offer_outstanding(
    redis_client: fakeredis.FakeRedis,
) -> None:
    run_id = _offered(redis_client, "offer-1", ttl=5)

    PipelineOfferMiddleware().before_process_message(None, _delivery(run_id, "offer-1"))

    assert redis_client.ttl(offer_key(run_id)) > OFFER_TTL_SECONDS - 5


def test_the_delivery_that_runs_clears_its_offer(redis_client: fakeredis.FakeRedis) -> None:
    run_id = _offered(redis_client, "offer-1", ttl=OFFER_TTL_SECONDS)

    PipelineOfferMiddleware().after_process_message(None, _delivery(run_id, "offer-1"))

    assert runs_with_outstanding_offers([run_id]) == set()


def test_a_stale_delivery_never_renews_or_clears_a_newer_offer(
    redis_client: fakeredis.FakeRedis,
) -> None:
    run_id = _offered(redis_client, "retry-sent-while-running", ttl=5)
    middleware = PipelineOfferMiddleware()

    middleware.before_process_message(None, _delivery(run_id, "offer-1"))
    middleware.after_process_message(None, _delivery(run_id, "offer-1"))

    assert redis_client.get(offer_key(run_id)) == b"retry-sent-while-running"
    assert redis_client.ttl(offer_key(run_id)) <= 5


def test_messages_without_an_offer_are_ignored(redis_client: fakeredis.FakeRedis) -> None:
    message = _delivery(uuid.uuid4(), None)

    PipelineOfferMiddleware().before_process_message(None, message)
    PipelineOfferMiddleware().after_process_message(None, message)

    assert redis_client.keys() == []


def test_a_message_without_a_run_id_touches_no_record(
    redis_client: fakeredis.FakeRedis,
) -> None:
    message = SimpleNamespace(args=("*",), options={OFFER_OPTION: "offer-1"})
    redis_client.set(offer_key("*"), "offer-1")

    PipelineOfferMiddleware().after_process_message(None, message)

    assert redis_client.get(offer_key("*")) == b"offer-1"


def test_only_runs_with_live_offers_are_reported(redis_client: fakeredis.FakeRedis) -> None:
    offered = _offered(redis_client, "queued", ttl=OFFER_TTL_SECONDS)
    lost = uuid.uuid4()

    assert runs_with_outstanding_offers([offered, lost]) == {offered}
    assert runs_with_outstanding_offers([]) == set()


def test_unreadable_offers_err_toward_offering(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "backend.core.clients.redis.get_redis",
        MagicMock(side_effect=ConnectionError("redis unavailable")),
    )
    run_id = uuid.uuid4()

    token = record_offer(run_id)
    PipelineOfferMiddleware().before_process_message(None, _delivery(run_id, token))

    assert token
    assert runs_with_outstanding_offers([run_id]) == set()
