from __future__ import annotations

import struct
import uuid

import pytest
from fastapi import HTTPException
from pgvector import Vector

from backend.modules.modeling.azure_container_apps import AzureInferenceRequestError
from backend.modules.modeling.errors import ModelInferenceError
from backend.modules.ontology.identity_resolution.candidates.embedding_inputs import EmbeddingBatch
from backend.modules.ontology.identity_resolution.candidates.embedding_refresh import (
    _BINARY_COPY_HEADER,
    _binary_embedding_copy_buffer,
    embed_texts_adaptively,
)


@pytest.mark.parametrize("request_id", [None, uuid.UUID(int=17)])
def test_binary_embedding_copy_buffer_preserves_vector_and_identity_fields(request_id) -> None:
    row_id = uuid.uuid4()
    entity_id = uuid.uuid4()
    embedding = [float(index) / 1024 for index in range(1024)]
    buffer = _binary_embedding_copy_buffer(
        [(row_id, entity_id, "food_facility", "a" * 64, embedding, request_id)]
    ).read()

    offset = len(_BINARY_COPY_HEADER)
    (field_count,) = struct.unpack_from(">h", buffer, offset)
    offset += 2
    fields: list[bytes | None] = []
    for _ in range(field_count):
        (length,) = struct.unpack_from(">i", buffer, offset)
        offset += 4
        fields.append(None if length == -1 else buffer[offset : offset + length])
        if length >= 0:
            offset += length

    assert field_count == 6
    assert fields[:4] == [
        row_id.bytes,
        entity_id.bytes,
        b"food_facility",
        ("a" * 64).encode(),
    ]
    assert Vector.from_binary(fields[4]).to_list() == pytest.approx(embedding)
    assert fields[5] == (request_id.bytes if request_id else None)
    assert struct.unpack_from(">h", buffer, offset) == (-1,)


def test_adaptive_embedding_splits_rejected_batches_and_preserves_order() -> None:
    calls: list[list[str]] = []

    def embed(texts: list[str]) -> list[list[float]]:
        calls.append(texts)
        if len(texts) > 2:
            raise RuntimeError("aggregate token budget exceeded")
        return [[float(int(text))] for text in texts]

    sleeps: list[float] = []

    assert embed_texts_adaptively(
        embed,
        ["0", "1", "2", "3", "4"],
        split_retry_delay=0.25,
        sleep=sleeps.append,
    ) == [
        [0.0],
        [1.0],
        [2.0],
        [3.0],
        [4.0],
    ]
    assert calls == [
        ["0", "1", "2", "3", "4"],
        ["0", "1"],
        ["2", "3", "4"],
        ["2"],
        ["3", "4"],
    ]
    assert sleeps == [0.25, 0.25]


def test_adaptive_embedding_recovers_single_input_after_provider_restart() -> None:
    calls = 0
    sleeps: list[float] = []

    def embed(_: list[str]) -> list[list[float]]:
        nonlocal calls
        calls += 1
        if calls < 4:
            raise RuntimeError("provider is restarting")
        return [[1.0]]

    assert embed_texts_adaptively(
        embed,
        ["only input"],
        singleton_retry_delays=(1.0, 2.0, 4.0),
        sleep=sleeps.append,
    ) == [[1.0]]
    assert calls == 4
    assert sleeps == [1.0, 2.0, 4.0]


def test_adaptive_embedding_raises_single_input_failure() -> None:
    calls = 0

    def reject(_: list[str]) -> list[list[float]]:
        nonlocal calls
        calls += 1
        raise RuntimeError("input exceeds model context")

    sleeps: list[float] = []
    with pytest.raises(RuntimeError, match="input exceeds model context"):
        embed_texts_adaptively(
            reject,
            ["only input"],
            singleton_retry_delays=(1.0, 2.0),
            sleep=sleeps.append,
        )
    assert calls == 3
    assert sleeps == [1.0, 2.0]


def test_m2_capacity_splits_preserve_exact_text_and_source_order():
    texts = ["same", "same", "third", "fourth"]
    refs = [
        {"asset_kind": "entity", "asset_id": str(uuid.UUID(int=i)), "properties": []}
        for i in range(1, 5)
    ]
    calls = []
    sleeps = []

    def embed(batch, *, source_refs):
        calls.append((list(batch), list(source_refs)))
        if len(batch) > 1:
            raise HTTPException(413, "Explicit payload capacity")
        identifier = uuid.UUID(source_refs[0]["asset_id"])
        return EmbeddingBatch([[float(identifier.int)]], [identifier])

    result = embed_texts_adaptively(embed, texts, source_refs=refs, sleep=sleeps.append)
    assert result == EmbeddingBatch(
        [[1.0], [2.0], [3.0], [4.0]], [uuid.UUID(int=i) for i in range(1, 5)]
    )
    assert calls == [
        (texts, refs),
        (texts[:2], refs[:2]),
        (texts[:1], refs[:1]),
        (texts[1:2], refs[1:2]),
        (texts[2:], refs[2:]),
        (texts[2:3], refs[2:3]),
        (texts[3:], refs[3:]),
    ]
    assert sleeps == []


@pytest.mark.parametrize("status", [401, 403, 404, 409, 422, 429, 500, 502, 503, 504])
def test_m2_authority_quota_and_provider_failures_do_not_fan_out(status):
    calls = []

    def reject(texts, *, source_refs):
        calls.append((texts, source_refs))
        raise HTTPException(status, "Terminal or ambiguous rejection")

    with pytest.raises(HTTPException) as error:
        embed_texts_adaptively(reject, ["one", "two"], source_refs=[{}, {}])
    assert error.value.status_code == status
    assert len(calls) == 1


@pytest.mark.parametrize("status", [200, 401, 403, 413, 422, 429, 500, 503])
def test_m2_splits_only_the_explicit_capacity_cause_of_wrapped_azure_failure(status):
    calls = []

    def embed(texts, *, source_refs):
        calls.append((list(texts), list(source_refs)))
        if len(texts) > 1:
            raise ModelInferenceError(
                "azure_inference_failed", "Provider rejected", status_code=502
            ) from AzureInferenceRequestError(status, b"Complete provider rejection")
        return EmbeddingBatch([[1.0]], [uuid.UUID(int=1 if texts[0] == "one" else 2)])

    if status == 413:
        assert embed_texts_adaptively(
            embed, ["one", "two"], source_refs=[{}, {}]
        ) == EmbeddingBatch([[1.0], [1.0]], [uuid.UUID(int=1), uuid.UUID(int=2)])
        assert len(calls) == 3
    else:
        with pytest.raises(ModelInferenceError):
            embed_texts_adaptively(embed, ["one", "two"], source_refs=[{}, {}])
        assert len(calls) == 1


def test_m2_single_input_capacity_or_unknown_failure_is_terminal():
    for rejection in (HTTPException(413), RuntimeError("Unclassified failure")):
        calls = []

        def reject(texts, *, source_refs):
            calls.append((texts, source_refs))
            raise rejection

        with pytest.raises(type(rejection)):
            embed_texts_adaptively(reject, ["complete input"], source_refs=[{}])
        assert len(calls) == 1


@pytest.mark.parametrize(("texts", "refs"), [(["one"], []), ([], [{}]), (["one", "two"], [{}])])
def test_m2_source_cardinality_is_checked_before_any_call(texts, refs):
    calls = []

    def embed(batch, *, source_refs):
        calls.append((batch, source_refs))
        return []

    with pytest.raises(ValueError, match="cardinality"):
        embed_texts_adaptively(embed, texts, source_refs=refs)
    assert calls == []


@pytest.mark.parametrize("result", [[[1.0]], EmbeddingBatch([], [])])
def test_source_aware_vectors_without_aligned_receipts_are_rejected(result):
    calls = []

    def embed(texts, *, source_refs):
        calls.append((texts, source_refs))
        return result

    with pytest.raises(ValueError, match="aligned inference receipts"):
        embed_texts_adaptively(embed, ["complete input"], source_refs=[{}])
    assert len(calls) == 1


@pytest.mark.parametrize("status_code", [401, 403, 404])
def test_fatal_client_errors_do_not_split_or_retry(status_code):
    calls = []
    sleeps = []

    def fail(batch):
        calls.append(list(batch))
        raise HTTPException(status_code=status_code, detail="fatal")

    with pytest.raises(HTTPException) as exc:
        embed_texts_adaptively(fail, ["a", "b", "c", "d"], sleep=sleeps.append)
    assert exc.value.status_code == status_code
    assert len(calls) == 1
    assert sleeps == []


@pytest.mark.parametrize("status_code", [400, 422])
def test_singleton_validation_errors_do_not_sleep_retry(status_code):
    calls = []
    sleeps = []

    def fail(batch):
        calls.append(list(batch))
        raise HTTPException(status_code=status_code, detail="invalid input")

    with pytest.raises(HTTPException) as exc:
        embed_texts_adaptively(fail, ["bad-input"], sleep=sleeps.append)
    assert exc.value.status_code == status_code
    assert len(calls) == 1
    assert sleeps == []
