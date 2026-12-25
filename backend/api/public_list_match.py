"""The free public "match two lists" tool behind lodgelabs.ai/match-two-lists.

``POST /api/tools/match-lists`` takes two lists of mapped rows (name, address,
city, postal code; the visitor's browser parses the CSV files and sends only
the mapped columns) and returns confident matches with their evidence, the
confident non-matches as a count, and the undecided pairs as a count with up
to ten examples.

No account and no retention: the lists exist only in this request's memory.
Nothing about them is written to the database, logged, or cached. The only
copy that leaves the request is the blocking text sent to the deployment's
hosted embedder.

Abuse and cost are bounded in four places, all before any money is spent:
the request body is read against a byte cap, each address and the whole tool
get fixed-window run limits in Redis (refused when Redis is unreachable),
each API process runs one match at a time, and a run whose embedding would
cost more than ``COST_CAP_USD`` is refused after its tokens are counted.
"""

from __future__ import annotations

import ipaddress
import logging
import threading
import traceback
from functools import lru_cache

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from backend.api.client_address import client_address
from backend.api.deps import get_session
from backend.core.clients.fixed_window import count_in_window
from backend.core.llm.dispatch import embedder_for_model, get_active_embedder
from backend.core.llm.registry import find_by_provider_and_id
from backend.core.ops.spend_gate import SpendLimitExceededError
from backend.modules.list_match.run import (
    MAX_ROWS,
    EmbeddingPrice,
    ListMatchCostCapExceeded,
    ListMatchInputError,
    run_list_match,
)
from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
    build_active_embedder,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/tools", tags=["tools"])

#: Largest request body read. Two lists of 5,000 rows with four 300-character
#: fields fit well inside it; anything bigger is refused unread.
MAX_BODY_BYTES = 4 * 1024 * 1024
#: Runs per address: a burst window and a daily window.
RUNS_PER_ADDRESS_10_MIN = 5
RUNS_PER_ADDRESS_DAY = 30
#: Runs per day across every caller, the tool's total spend ceiling
#: (``RUNS_PER_DAY_TOTAL`` x ``COST_CAP_USD`` at most, $30 a day).
RUNS_PER_DAY_TOTAL = 300
#: The most one run may spend on embeddings, in US dollars.
#: Sized so a full run fits on the byte upper bound non-OpenAI embedders are
#: counted with: two lists of 5,000 rows average about 55 bytes a row, 550,000
#: bytes, $0.08 at Gemini's $0.15 per million tokens. The billed count is lower.
COST_CAP_USD = 0.10
#: Simultaneous embedding requests one run makes.
EMBED_REQUEST_CONCURRENCY = 8
#: The embedder the matcher uses when this deployment has it. It takes 2,048
#: inputs per request and its tokens are counted exactly, so a full-size run is
#: a handful of requests and its cost line is the real one.
PREFERRED_EMBEDDING_MODEL = "openai:text-embedding-3-small"

#: One run at a time per API process: a run is seconds of CPU on a process
#: that also serves the product.
_RUN_SLOT = threading.BoundedSemaphore(1)


class MappedRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = ""
    address: str = ""
    city: str = ""
    postal_code: str = ""


class MatchListsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Bounded here so a body of millions of tiny rows is refused while it is
    # parsed, not after.
    list_a: list[MappedRow] = Field(max_length=MAX_ROWS)
    list_b: list[MappedRow] = Field(max_length=MAX_ROWS)


def _refuse(code: int, message: str, *, retry_after: int | None = None) -> HTTPException:
    headers = {"Retry-After": str(retry_after)} if retry_after else None
    return HTTPException(status_code=code, detail=message, headers=headers)


def _limit_key(address: str) -> str:
    """The address a limit counts against: an IPv6 caller's whole /64.

    One IPv6 subscriber is routinely handed a /64 and can rotate through its
    addresses, so counting single IPv6 addresses would not limit anyone.
    """
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return f"ip:{address}"
    if isinstance(parsed, ipaddress.IPv6Address):
        if parsed.ipv4_mapped is not None:
            return f"ip:{parsed.ipv4_mapped}"
        return f"net:{ipaddress.ip_network(f'{parsed}/64', strict=False)}"
    return f"ip:{parsed}"


def _enforce_run_limits(address: str) -> None:
    """Count this run against its address and the tool; refuse past any limit."""
    key = _limit_key(address)
    windows = (
        (key, 600, RUNS_PER_ADDRESS_10_MIN),
        (key, 86_400, RUNS_PER_ADDRESS_DAY),
        ("all", 86_400, RUNS_PER_DAY_TOTAL),
    )
    for identifier, window, limit in windows:
        try:
            counted = count_in_window("list-match", [identifier], window_seconds=window)
        except Exception as exc:
            raise _refuse(503, "The matcher is unavailable right now. Try again shortly.") from exc
        if counted.counts[0] > limit:
            who = "today" if identifier == "all" else "from your network"
            raise _refuse(
                429,
                f"The free matcher has reached its run limit {who}. Try again later.",
                retry_after=counted.resets_in,
            )


async def _read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise _refuse(413, "These lists are too large for the free matcher.")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY_BYTES:
            raise _refuse(413, "These lists are too large for the free matcher.")
    return bytes(body)


def _parse(body: bytes) -> MatchListsRequest:
    try:
        return MatchListsRequest.model_validate_json(body)
    except ValidationError as exc:
        raise _refuse(
            422, f"The request is not two lists of up to {MAX_ROWS:,} mapped rows."
        ) from exc


@lru_cache(maxsize=1)
def _token_encoding():
    import tiktoken

    # text-embedding-3-small, the deployment's embedder, bills cl100k_base
    # tokens, so this count is the billed count, not an estimate.
    return tiktoken.get_encoding("cl100k_base")


def _count_tokens(texts: list[str]) -> int:
    encoding = _token_encoding()
    return sum(len(tokens) for tokens in encoding.encode_batch(texts))


def _count_tokens_upper_bound(texts: list[str]) -> int:
    """UTF-8 bytes: no byte-level BPE tokenizer makes more tokens than bytes."""
    return sum(len(text.encode("utf-8")) for text in texts)


def _run(payload: MatchListsRequest) -> dict:
    with get_session() as session:
        # get_active_embedder runs the spend gate and is the fallback. The
        # preferred model takes a 5,000 x 5,000 run in about three seconds,
        # where Gemini's per-minute quota refuses one that size.
        active = get_active_embedder(session)
        config = embedder_for_model(session, PREFERRED_EMBEDDING_MODEL) or active
        row = find_by_provider_and_id(session, config.provider, config.model)
    if row is None or row.input_price_per_1m is None:
        raise RuntimeError(
            f"embedding model {config.provider}/{config.model} has no price; "
            "the matcher cannot enforce its cost cap"
        )
    exact_tokens = config.provider == "openai"
    return run_list_match(
        [item.model_dump() for item in payload.list_a],
        [item.model_dump() for item in payload.list_b],
        embed_texts=build_active_embedder(config, request_concurrency=EMBED_REQUEST_CONCURRENCY),
        # cl100k_base is exact only for OpenAI's embedders. Any other provider
        # is capped on an upper bound, so the cap can refuse but never overspend.
        count_tokens=_count_tokens if exact_tokens else _count_tokens_upper_bound,
        tokens_exact=exact_tokens,
        price=EmbeddingPrice(model=config.model, usd_per_million_tokens=row.input_price_per_1m),
        cost_cap_usd=COST_CAP_USD,
    )


@router.post("/match-lists")
async def match_lists(request: Request) -> JSONResponse:
    """Match two mapped lists; see the module docstring for limits and retention."""
    body = await _read_body(request)
    if not _RUN_SLOT.acquire(blocking=False):
        raise _refuse(
            429, "The matcher is busy with another run. Try again in a minute.", retry_after=30
        )
    try:
        # Parsed off the event loop: up to 4 MB of JSON would stall product traffic.
        payload = await run_in_threadpool(_parse, body)
        await run_in_threadpool(_enforce_run_limits, client_address(request))
        try:
            result = await run_in_threadpool(_run, payload)
        except ListMatchInputError as exc:
            raise _refuse(422, str(exc)) from exc
        except ListMatchCostCapExceeded as exc:
            raise _refuse(413, str(exc)) from exc
        except SpendLimitExceededError as exc:
            logger.warning("list match refused by the spend gate: %s", exc)
            raise _refuse(503, "The free matcher is paused. Try again later.") from exc
        except Exception as exc:
            # A warning with the code path only. logger.exception would raise a
            # Sentry event, and Sentry attaches frame locals and the request
            # body: the visitor's rows would be retained outside this request.
            logger.warning(
                "list match failed: %s (rows a=%d b=%d)\n%s",
                type(exc).__name__,
                len(payload.list_a),
                len(payload.list_b),
                "".join(traceback.format_tb(exc.__traceback__)),
            )
            raise _refuse(503, "The matcher could not finish this run. Try again shortly.") from exc
    finally:
        _RUN_SLOT.release()
    logger.info(
        "list match done rows_a=%d rows_b=%d pairs=%d matches=%d undecided=%d tokens=%d ms=%d",
        result["lists"]["a"]["rows"],
        result["lists"]["b"]["rows"],
        result["pairs_scored"],
        len(result["matches"]),
        result["needs_judgment"]["count"],
        result["cost"]["embedding_tokens"],
        result["elapsed_ms"],
    )
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


__all__ = ["router"]
