"""One outstanding advance offer per managed-pipeline run.

The scheduler re-offers open runs that have not moved, to recover a lost
offer. A delivery that metering or fair turns defers is not lost, it comes
back, so re-offering it stacked a message per run per tick. Each send now
records a token for its run, every delivery of that message renews it, and
the delivery that runs clears it. The scheduler skips runs whose token is
live; a truly lost offer stops renewing and lapses within the TTL.

Only recovery offers are suppressed. Explicit offers (run start, live
control, contention retry) always send and replace the token, so a
finishing delivery never clears an offer sent after it.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from typing import Any

import dramatiq

from backend.core.clients import redis as _redis

logger = logging.getLogger(__name__)

#: How long an offer stays outstanding with no delivery renewing it. A
#: deferred delivery returns about once a minute.
OFFER_TTL_SECONDS = 600

#: Message option carrying the offer token (the run is the first argument).
#: A token, not the message id, so it is recorded before the send and is
#: the same on every deferral's copy of the message.
OFFER_OPTION = "pipeline_run_offer"


def offer_key(run_id: uuid.UUID | str) -> str:
    return f"lodge:pipeline_run_offer:{run_id}"


def record_offer(run_id: uuid.UUID) -> str:
    """Record a new outstanding offer for the run and return its token.

    A failure is logged: without the record the scheduler re-offers the run,
    as it did before records existed.
    """
    token = uuid.uuid4().hex
    try:
        _redis.get_redis().set(offer_key(run_id), token, ex=OFFER_TTL_SECONDS)
    except Exception:
        logger.warning("Could not record the advance offer for run %s", run_id, exc_info=True)
    return token


def runs_with_outstanding_offers(run_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """The runs whose offer is queued, deferred, or not yet run.

    One round trip for all runs. An unreadable record counts as none, so
    recovery errs toward offering.
    """
    ids = list(run_ids)
    if not ids:
        return set()
    try:
        with _redis.get_redis().pipeline(transaction=False) as pipe:
            for run_id in ids:
                pipe.exists(offer_key(run_id))
            found = pipe.execute()
    except Exception:
        logger.warning("Could not read advance offers; offering every run", exc_info=True)
        return set()
    return {run_id for run_id, exists in zip(ids, found, strict=True) if exists}


class PipelineOfferMiddleware(dramatiq.Middleware):
    """Renew an offer on every delivery and clear it once a delivery runs.

    Installed ahead of the middlewares that defer deliveries, so a delivery
    they send back has already renewed its offer.
    """

    def before_process_message(self, broker: Any, message: Any) -> None:
        _update_offer(message, expire_seconds=OFFER_TTL_SECONDS)

    def after_process_message(
        self, broker: Any, message: Any, *, result: Any = None, exception: Any = None
    ) -> None:
        _update_offer(message, expire_seconds=None)


def _update_offer(message: Any, *, expire_seconds: int | None) -> None:
    token = message.options.get(OFFER_OPTION)
    if not isinstance(token, str) or not message.args:
        return
    try:
        # Only a run id names a record: a malformed message touches no key.
        run_id = uuid.UUID(str(message.args[0]))
    except ValueError:
        return
    try:
        _redis.apply_if_token(
            _redis.get_redis(), offer_key(run_id), token, expire_seconds=expire_seconds
        )
    except Exception:  # noqa: BLE001 - a missed update only re-offers the run
        logger.warning("Could not update the advance offer for run %s", run_id, exc_info=True)
