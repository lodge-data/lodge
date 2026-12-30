"""Mid-run steering queue for live agent conversations.

Operators type follow-up instructions while a run is still streaming.
Each instruction lands in a Redis list keyed by conversation id; the
agent loop drains the list at the top of every iteration and injects
the messages as user-role turns, so a running agent can change course
without being stopped and restarted.

Two keys per conversation:

- ``agent:steering:active:{id}`` -- marker that a run is currently
  draining the queue. Set when the SSE stream starts, refreshed on
  every drain, deleted when the stream ends. TTL-bounded so a crashed
  backend cannot leave a conversation advertised as steerable forever.
- ``agent:steering:queue:{id}`` -- pending messages as JSON
  ``{"text", "created_at"}`` entries. TTL-bounded so a message that
  races past a run's final drain cannot leak into an unrelated run
  hours later.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone

from redis.exceptions import RedisError

import backend.core.clients.redis as redis_client
from backend.core.conversation_runtime import conversation_runtime_key

logger = logging.getLogger(__name__)

# A drain happens once per loop iteration (one LLM call plus its tool
# batch), which comfortably fits inside this window even for slow
# providers; the drain refreshes the marker as a heartbeat. If the
# backend dies mid-run the marker expires instead of leaving the
# conversation permanently "steerable".
RUN_ACTIVE_TTL_SECONDS = 900

# Upper bound on how long an undrained steering message survives.
# Normal runs drain every iteration and the stream route does a final
# drain on shutdown, so this only matters for the narrow race where an
# enqueue lands after the final drain.
STEERING_QUEUE_TTL_SECONDS = 3600

# Framing prefix for injected steering turns. The bracket framing
# mirrors the loop's existing "[system] ..." nudges so the model
# treats it as an in-band operator instruction, not a fresh question.
STEERING_PREFIX = "[operator steering] "


class NoActiveRunError(Exception):
    """Raised when steering is requested but no run is draining the queue."""


def steering_user_message(text: str) -> dict[str, str]:
    """OpenAI-format user turn injected into the live loop history."""
    return {"role": "user", "content": f"{STEERING_PREFIX}{text}"}


def mark_run_active(conversation_id: uuid.UUID) -> None:
    """Open the steering window for a conversation's run."""
    redis_client.get_redis().set(_active_key(conversation_id), "1", ex=RUN_ACTIVE_TTL_SECONDS)


def clear_run_active(conversation_id: uuid.UUID) -> None:
    """Close the steering window; new steer requests will 404."""
    redis_client.get_redis().delete(_active_key(conversation_id))


def is_run_active(conversation_id: uuid.UUID) -> bool:
    """True while a run is draining this conversation's steering queue."""
    return bool(redis_client.get_redis().exists(_active_key(conversation_id)))


def enqueue_steering_message(conversation_id: uuid.UUID, text: str) -> dict[str, str]:
    """Queue ``text`` for the conversation's live run.

    Raises :class:`NoActiveRunError` when no run is currently draining
    the queue -- the API layer translates that into a 404 so the client
    falls back to its local queue-and-resubmit path.
    """
    if not is_run_active(conversation_id):
        raise NoActiveRunError(f"No active run for conversation {conversation_id}")
    entry = {
        "text": text,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    pipe = redis_client.get_redis().pipeline()
    pipe.rpush(_queue_key(conversation_id), json.dumps(entry))
    pipe.expire(_queue_key(conversation_id), STEERING_QUEUE_TTL_SECONDS)
    pipe.execute()
    return entry


def has_steering(conversation_id: uuid.UUID) -> bool:
    """True when a message waits to be drained. Leaves it in the queue.

    An unreachable Redis reads as no message, so a long wait survives a restart
    of it. The loop's own drain picks the message up on the next step.
    """
    try:
        return bool(redis_client.get_redis().llen(_queue_key(conversation_id)))
    except RedisError:
        logger.warning("Could not check for a new message (conversation=%s)", conversation_id)
        return False


def drain_steering_texts(conversation_id: uuid.UUID) -> list[str]:
    """Pop every pending steering message, oldest first.

    Also refreshes the run-active marker as a heartbeat: the loop
    drains once per iteration, so a live run keeps its window open
    while a dead one ages out via the TTL.
    """
    client = redis_client.get_redis()
    pipe = client.pipeline()
    pipe.lrange(_queue_key(conversation_id), 0, -1)
    pipe.delete(_queue_key(conversation_id))
    raw_entries, _ = pipe.execute()
    client.expire(_active_key(conversation_id), RUN_ACTIVE_TTL_SECONDS)
    texts: list[str] = []
    for raw in raw_entries:
        try:
            entry = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(entry, dict) and isinstance(entry.get("text"), str):
            texts.append(entry["text"])
    return texts


def _queue_key(conversation_id: uuid.UUID) -> str:
    return conversation_runtime_key("agent:steering:queue", conversation_id)


def _active_key(conversation_id: uuid.UUID) -> str:
    return conversation_runtime_key("agent:steering:active", conversation_id)
