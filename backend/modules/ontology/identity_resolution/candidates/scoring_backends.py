"""Categorical entity-resolution adjudication backends (M3 reranker + LLM judge).

The GPU-served M3 remote-scoring pipeline (``_score_pairs_remote`` and
``run_learned_pair_scores``) lives here because ``test_learned_scorer_backend``
monkeypatches ``scoring_backends._score_pairs_remote`` and
``scoring_backends.time`` directly -- those names must resolve against THIS
module's globals, so this file cannot be a thin re-export shim for them.
Everything else that doesn't need to share that namespace (rendering,
identity evidence, the LLM-judge dispatch, and the
shared backend-identity constants) has been split into sibling modules and
is re-exported below for import-site stability.
"""

from __future__ import annotations

import contextvars
import logging
import os
import time
import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.identity_resolution.candidates.adjudication_constants import (
    RESOLUTION_ENGINE_DETERMINISTIC_SQL,
    RESOLUTION_ENGINE_HUMAN_REVIEW,
    RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    RESOLUTION_ENGINE_LLM_JUDGE,
    RESOLUTION_ENGINE_PROBABILISTIC_FS,
    SCALABLE_PROBABILISTIC_SCORING_BACKENDS,
    PairResolutionResult,
    scalable_probabilistic_scoring_backend,
)
from backend.modules.ontology.identity_resolution.candidates.identity_evidence import (
    derive_identity_evidence,
)
from backend.modules.ontology.identity_resolution.candidates.llm_judge_dispatch import (
    run_llm_judge_pair_scores,
)
from backend.modules.ontology.identity_resolution.candidates.reranker_rendering import (
    _entity_snapshot,
    render_entity_for_learned_scorer,
)
from backend.modules.ontology.identity_resolution.candidates.scorer_config import (
    LEARNED_SCORER_MODEL_ENV,
    LEARNED_SCORER_PROGRESS_LOG_ENV,
    LEARNED_SCORER_RENDER_VERSION_ENV,
    LEARNED_SCORER_URL_ENV,
    _remote_scorer_batch_size,
    _remote_scorer_concurrency,
    _remote_scorer_headers,
    adjudicator_available,
    learned_scorer_model_path,
    learned_scorer_remote_url,
    learned_scorer_render_version,
    learned_scorer_served_model_id,
    remote_scorer_metadata,
    remote_scorer_outcome_thresholds,
    validate_remote_scorer_contract,
)
from backend.modules.ontology.identity_resolution.outcomes import PairResolution
from backend.modules.ontology.identity_resolution.pair_verdicts import pair_content_digest
from backend.modules.ontology.identity_resolution.runs.run_leases import (
    ResolutionRunLeaseLost,
)
from backend.modules.ontology.identity_resolution.types import (
    AdjudicatorFailedError,
    ResolutionRunCancelled,
)

if TYPE_CHECKING:
    from backend.modules.ontology.identity_resolution.durable_checkpoints import (
        ResolutionCheckpointStore,
    )

# Re-exported for import-site stability (moved to adjudication_constants.py /
# llm_judge_dispatch.py / reranker_rendering.py /
# identity_evidence.py; ruff/pyflakes would flag these as unused otherwise).
__all__ = [
    "AdjudicatorFailedError",
    "LEARNED_SCORER_MODEL_ENV",
    "LEARNED_SCORER_RENDER_VERSION_ENV",
    "LEARNED_SCORER_URL_ENV",
    "PairResolutionResult",
    "RESOLUTION_ENGINE_DETERMINISTIC_SQL",
    "RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER",
    "RESOLUTION_ENGINE_LLM_JUDGE",
    "SCALABLE_PROBABILISTIC_SCORING_BACKENDS",
    "adjudicator_available",
    "learned_scorer_model_path",
    "learned_scorer_remote_url",
    "learned_scorer_render_version",
    "learned_scorer_served_model_id",
    "remote_scorer_metadata",
    "remote_scorer_outcome_thresholds",
    "render_entity_for_learned_scorer",
    "run_learned_pair_scores",
    "run_llm_judge_pair_scores",
    "RESOLUTION_ENGINE_HUMAN_REVIEW",
    "RESOLUTION_ENGINE_PROBABILISTIC_FS",
    "scalable_probabilistic_scoring_backend",
    "validate_remote_scorer_contract",
]


logger = logging.getLogger(__name__)


def _pack_batches(
    keys: list[str],
    pairs: list[list[str]],
    *,
    batch_size: int,
    batch_bytes: int | None,
) -> list[tuple[list[str], list[list[str]]]]:
    """Consecutive batches of at most ``batch_size`` pairs and ``batch_bytes`` of text.

    A pair larger than ``batch_bytes`` on its own still goes, alone in its batch.
    """

    batches: list[tuple[list[str], list[list[str]]]] = []
    batch_keys: list[str] = []
    batch_pairs: list[list[str]] = []
    batch_text_bytes = 0
    for key, pair in zip(keys, pairs):
        pair_bytes = sum(len(text.encode("utf-8")) for text in pair)
        full = len(batch_pairs) >= batch_size or (
            batch_bytes is not None and batch_text_bytes + pair_bytes > batch_bytes
        )
        if batch_pairs and full:
            batches.append((batch_keys, batch_pairs))
            batch_keys, batch_pairs, batch_text_bytes = [], [], 0
        batch_keys.append(key)
        batch_pairs.append(pair)
        batch_text_bytes += pair_bytes
    if batch_pairs:
        batches.append((batch_keys, batch_pairs))
    return batches


def _score_pairs_remote(
    url: str,
    keys: list[str],
    pairs: list[list[str]],
    *,
    batch_size: int | None = None,
    model_identity: str | None = None,
    on_scored: Callable[[int], None] | None = None,
    checkpoint_store: "ResolutionCheckpointStore | None" = None,
    score_batch: Callable[[list[list[str]]], list[dict[str, Any]]] | None = None,
    max_in_flight: int | None = None,
    batch_bytes: int | None = None,
) -> dict[str, PairResolution]:
    """POST rendered pairs to the GPU-served multi-outcome reranker; return
    ``{key: PairResolution}``.

    The served model adjudicates each pair with vLLM constrained decoding over the
    five outcome option tokens, returning ``{"results": [{"outcome", "confidence"},
    ...]}`` -- the server owns the option-token softmax, so the resolver host stays
    model-free. A constrained single-token decode produces no free-text rationale.

    ``max_in_flight`` caps concurrent batches below the env concurrency, e.g. at
    the governed inference policy's concurrent request quota. ``batch_bytes``
    also bounds each batch's text (see ``_pack_batches``).
    """

    from concurrent.futures import ThreadPoolExecutor, as_completed

    import httpx  # deferred: only needed when a remote scorer is configured

    endpoint = url.rstrip("/") + ("/predict" if score_batch else "/score")
    batch_size = _remote_scorer_batch_size() if batch_size is None else batch_size
    # Build batches up front so they can be dispatched concurrently: keeping
    # several batches in flight overlaps upload, admission, and transfer with
    # GPU compute instead of idling a full round-trip between sequential POSTs
    # (the throughput wall at entity scale).
    batches = _pack_batches(keys, pairs, batch_size=batch_size, batch_bytes=batch_bytes)
    if not batches:
        return {}
    workers = max(1, min(_remote_scorer_concurrency(), len(batches), max_in_flight or len(batches)))
    progress_log = os.environ.get(LEARNED_SCORER_PROGRESS_LOG_ENV, "").strip() == "1"
    # Every pair a run of this project already scored with this model and this
    # exact text is answered from its stored verdict, whatever else this call
    # scores: a retry, a resumed run, or a re-run after a source refresh pays
    # only for new and changed pairs.
    verdicts = checkpoint_store.pair_verdicts if checkpoint_store is not None else None
    identity = model_identity or endpoint
    content_digests = (
        {
            key: pair_content_digest(model_identity=identity, key=key, pair=pair)
            for key, pair in zip(keys, pairs)
        }
        if verdicts is not None
        else {}
    )
    by_digest = verdicts.load(content_digests.values()) if verdicts is not None else {}
    # Read by the request threads while ``scores`` grows, so it stays frozen.
    stored = {
        key: by_digest[digest] for key, digest in content_digests.items() if digest in by_digest
    }
    scores: dict[str, PairResolution] = dict(stored)
    if progress_log:
        logger.warning(
            "remote learned scorer start: pairs=%d batches=%d stored_pairs=%d "
            "batch_size=%d workers=%d endpoint=%s",
            len(pairs),
            len(batches),
            len(scores),
            batch_size,
            workers,
            endpoint,
        )

    if on_scored is not None and stored:
        # Stored verdicts are adjudicated pairs from the operator's perspective.
        on_scored(len(stored))
    if len(stored) == len(keys):
        if progress_log:
            logger.warning(
                "remote learned scorer answered from stored verdicts: scored_pairs=%d/%d",
                len(stored),
                len(pairs),
            )
        return stored

    with httpx.Client(timeout=180.0) as client:

        def _post(
            batch: tuple[int, list[str], list[list[str]]],
        ) -> list[tuple[str, PairResolution]]:
            batch_index, chunk_keys, chunk_pairs = batch
            # Stored pairs are already in ``scores``; score only the missing ones.
            missing = [
                (key, pair) for key, pair in zip(chunk_keys, chunk_pairs) if key not in stored
            ]
            if not missing:
                return []

            def _score_missing(
                rows: list[tuple[str, list[str]]],
            ) -> list[tuple[str, PairResolution]]:
                if score_batch is not None:
                    returned = score_batch([pair for _key, pair in rows])
                    if len(returned) != len(rows):
                        raise ValueError("governed scorer returned a mismatched batch size")
                    return [
                        (key, PairResolution.from_payload(value))
                        for (key, _pair), value in zip(rows, returned)
                    ]
                response = None
                for attempt in range(4):
                    try:
                        response = client.post(
                            endpoint,
                            json={"pairs": [pair for _key, pair in rows]},
                            headers=_remote_scorer_headers(url),
                        )
                        if response.status_code == 422:
                            if len(rows) > 1:
                                midpoint = len(rows) // 2
                                return [
                                    *_score_missing(rows[:midpoint]),
                                    *_score_missing(rows[midpoint:]),
                                ]
                            raise ValueError(
                                "remote scorer rejected pair "
                                f"key={rows[0][0]} batch={batch_index}: {response.text}"
                            )
                        response.raise_for_status()
                        break
                    except ValueError:
                        raise
                    except httpx.HTTPError as exc:
                        if isinstance(exc, httpx.ReadTimeout) and len(rows) > 1:
                            midpoint = len(rows) // 2
                            logger.warning(
                                "remote learned scorer batch timed out; splitting "
                                "batch_size=%d into %d and %d rows",
                                len(rows),
                                midpoint,
                                len(rows) - midpoint,
                            )
                            return [
                                *_score_missing(rows[:midpoint]),
                                *_score_missing(rows[midpoint:]),
                            ]
                        if attempt == 3:
                            raise
                        delay_seconds = 1.0 * (2**attempt)
                        logger.warning(
                            "remote learned scorer request failed; retrying in %.1fs",
                            delay_seconds,
                            exc_info=True,
                        )
                        time.sleep(delay_seconds)
                if response is None:
                    raise RuntimeError("remote scorer request did not produce a response")
                returned = response.json().get("results", [])
                if len(returned) != len(rows):
                    raise ValueError("remote scorer returned a mismatched batch size")
                return [
                    (key, PairResolution.from_payload(value))
                    for (key, _pair), value in zip(rows, returned)
                ]

            return _score_missing(missing)

        # httpx.Client is thread-safe; the pool bounds in-flight requests.
        # Persist each returned batch as soon as it completes so an interrupted
        # long shard loses at most in-flight requests, not every completed
        # request waiting behind an earlier slow batch.
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(contextvars.copy_context().run, _post, (index, chunk_keys, chunk_pairs))
                for index, (chunk_keys, chunk_pairs) in enumerate(batches, start=1)
            ]
            try:
                for index, future in enumerate(as_completed(futures), start=1):
                    scored = future.result()
                    scores.update(scored)
                    if on_scored is not None and scored:
                        on_scored(len(scored))
                    if verdicts is not None and scored:
                        # content_digests spans every input key when the store is
                        # on: a miss here is an invariant break, not a skip.
                        verdicts.save([(content_digests[key], score) for key, score in scored])
                    if progress_log and (index == 1 or index == len(batches) or index % 25 == 0):
                        logger.warning(
                            "remote learned scorer progress: "
                            "completed_batches=%d/%d scored_pairs=%d/%d",
                            index,
                            len(batches),
                            len(scores),
                            len(pairs),
                        )
            except BaseException:
                # A raise mid-loop (e.g. a cooperative run cancel from
                # ``on_scored``) must not wait behind every not-yet-started
                # batch POST: cancel the pending futures so the pool drains in
                # one in-flight round-trip instead of the whole shard.
                pool.shutdown(wait=False, cancel_futures=True)
                raise
    return scores


def run_learned_pair_scores(
    *,
    model_path: str,
    entities: list[Entity],
    pair_keys: set[str],
    remote_url: str | None = None,
    render_version: int = 1,
    on_scored: Callable[[int], None] | None = None,
    checkpoint_store: "ResolutionCheckpointStore | None" = None,
    model_identity: str | None = None,
    score_batch: Callable[[list[list[str]]], list[dict[str, Any]]] | None = None,
    max_in_flight: int | None = None,
    batch_bytes: int | None = None,
) -> PairResolutionResult | None:
    """Adjudicate pairs with the served M3 multi-outcome reranker, emitting one of
    the five categorical RESOLUTION_OUTCOMES per pair.

    The model is GPU-served: the resolver host renders each pair and POSTs it to the
    endpoint, which adjudicates with vLLM constrained decoding over the outcome
    option tokens and returns ``{outcome, confidence}``. Returns ``None`` when no
    ``remote_url`` is configured (M3 is not served -- the caller falls through to the
    LLM-judge stand-in) or when the endpoint fails, so a configured-but-broken
    endpoint logs loudly and steps aside rather than aborting the run.
    """

    if not remote_url:
        # M3 is not served. The caller falls through to the LLM-judge stand-in.
        return None

    entity_lookup = {entity.id: entity for entity in entities}
    keys: list[str] = []
    pairs: list[list[str]] = []
    for key in sorted(pair_keys):
        try:
            left_id, right_id = [uuid.UUID(part) for part in key.split(":")]
        except (TypeError, ValueError):
            continue
        left = entity_lookup.get(left_id)
        right = entity_lookup.get(right_id)
        if left is None or right is None:
            continue
        keys.append(key)
        left_snapshot = _entity_snapshot(left)
        right_snapshot = _entity_snapshot(right)
        pair = [
            render_entity_for_learned_scorer(left, render_version=render_version),
            render_entity_for_learned_scorer(right, render_version=render_version),
        ]
        if render_version >= 6:
            pair.append(derive_identity_evidence(left_snapshot, right_snapshot))
        pairs.append(pair)

    transport_kwargs: dict[str, Any] = {}
    if score_batch is not None:
        transport_kwargs["score_batch"] = score_batch
    try:
        outcomes = (
            _score_pairs_remote(
                remote_url,
                keys,
                pairs,
                model_identity=(model_identity or f"{model_path}|render_v{render_version}"),
                on_scored=on_scored,
                checkpoint_store=checkpoint_store,
                max_in_flight=max_in_flight,
                batch_bytes=batch_bytes,
                **transport_kwargs,
            )
            if pairs
            else {}
        )
    except (ResolutionRunCancelled, ResolutionRunLeaseLost, AdjudicatorFailedError):
        # A governed hold already carries its own specific reason.
        raise
    except Exception as exc:
        # This layer holds the cause (exception, endpoint); raise here instead
        # of returning an overloaded None for the caller to pattern-match.
        if score_batch is not None:
            raise AdjudicatorFailedError(
                f"Configured Model Workspace inference failed ({type(exc).__name__}: {exc}); "
                "holding the run without falling back to another scorer"
            ) from exc
        raise AdjudicatorFailedError(
            f"the configured M3 reranker endpoint {remote_url} failed after "
            f"retries ({type(exc).__name__}: {exc}); holding the run rather than "
            "degrading to the LLM judge (restore serving or unset "
            "LODGE_LEARNED_SCORER_URL, then re-run)"
        ) from exc
    return PairResolutionResult(
        outcomes=outcomes,
        scoring_backend=RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    )
