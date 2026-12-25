"""Bounded HTTP body reads decode within the cap and refuse what they cannot bound."""

from __future__ import annotations

import gzip
import zlib
from collections.abc import AsyncIterator, Iterator

import httpx
import pytest

from backend.core.io.http_body import (
    ACCEPT_ENCODING,
    AsyncBoundedBodyTransport,
    BodyDecodeError,
    BodyTooLargeError,
    BoundedBodyTransport,
    BoundedDecoder,
    aiter_bounded_body,
    bounded_request_headers,
    iter_bounded_body,
)
from backend.tests.support.decompression_bomb import (
    BOMB_DECODED_BYTES,
    PEAK_BUDGET_BYTES,
    async_traced_peak,
    bomb_response,
    traced_peak,
)

pytestmark = pytest.mark.unit

_BODY = b"lodge " * 1000


def _chunks(data: bytes, size: int = 7) -> Iterator[bytes]:
    for start in range(0, len(data), size):
        yield data[start : start + size]


async def _async_chunks(data: bytes) -> AsyncIterator[bytes]:
    for chunk in _chunks(data):
        yield chunk


def _streamed(data: bytes, encoding: str | None) -> httpx.Response:
    headers = {"content-encoding": encoding} if encoding else {}
    return httpx.Response(
        200,
        request=httpx.Request("GET", "https://example.com/"),
        headers=headers,
        content=_chunks(data),
    )


def _read(response: httpx.Response, limit: int) -> bytes:
    return b"".join(iter_bounded_body(response, limit))


def _raw_deflate(data: bytes) -> bytes:
    compressor = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    return compressor.compress(data) + compressor.flush()


@pytest.mark.parametrize(
    ("encoding", "encoded"),
    [
        (None, _BODY),
        ("identity", _BODY),
        ("gzip", gzip.compress(_BODY)),
        ("x-gzip", gzip.compress(_BODY)),
        ("deflate", zlib.compress(_BODY)),
        ("deflate", _raw_deflate(_BODY)),
    ],
)
def test_a_body_under_the_limit_decodes_in_full(encoding: str | None, encoded: bytes) -> None:
    assert _read(_streamed(encoded, encoding), len(_BODY)) == _BODY


@pytest.mark.parametrize("encoding", [None, "gzip", "deflate"])
def test_a_body_over_the_limit_stops_one_byte_past_it(encoding: str | None) -> None:
    encoded = {None: _BODY, "gzip": gzip.compress(_BODY), "deflate": zlib.compress(_BODY)}[encoding]

    body = _read(_streamed(encoded, encoding), 100)

    assert body == _BODY[:101]


@pytest.mark.parametrize("encoding", ["br", "zstd", "gzip, br", "gzip, gzip", "compress"])
def test_an_encoding_that_cannot_be_bounded_is_refused(encoding: str) -> None:
    with pytest.raises(httpx.DecodingError, match="was not offered"):
        _read(_streamed(b"anything", encoding), 1024)


def test_a_corrupt_gzip_body_is_refused() -> None:
    with pytest.raises(httpx.DecodingError, match="gzip response body is corrupt"):
        _read(_streamed(b"this is not gzip at all", "gzip"), 1024)


def test_a_response_httpx_already_read_is_served_from_its_content() -> None:
    response = httpx.Response(200, content=_BODY)

    assert _read(response, 10) == _BODY[:11]
    assert _read(httpx.Response(200, content=b""), 10) == b""


def test_a_gzip_bomb_is_decoded_only_up_to_the_limit() -> None:
    request = httpx.Request("GET", "https://example.com/")

    body, peak = traced_peak(lambda: _read(bomb_response(request, asynchronous=False), 1000))

    assert body == bytes(1001)
    assert peak < PEAK_BUDGET_BYTES


def test_a_gzip_bomb_under_a_large_limit_decodes_in_full() -> None:
    request = httpx.Request("GET", "https://example.com/")

    body = _read(bomb_response(request, asynchronous=False), BOMB_DECODED_BYTES)

    assert len(body) == BOMB_DECODED_BYTES


async def test_the_async_reader_bounds_a_gzip_bomb() -> None:
    request = httpx.Request("GET", "https://example.com/")

    async def read() -> bytes:
        response = bomb_response(request, asynchronous=True)
        return b"".join([chunk async for chunk in aiter_bounded_body(response, 1000)])

    body, peak = await async_traced_peak(read)

    assert body == bytes(1001)
    assert peak < PEAK_BUDGET_BYTES


async def test_the_async_reader_decodes_deflate_in_full() -> None:
    response = httpx.Response(
        200,
        request=httpx.Request("GET", "https://example.com/"),
        headers={"content-encoding": "deflate"},
        content=_async_chunks(zlib.compress(_BODY)),
    )

    body = b"".join([chunk async for chunk in aiter_bounded_body(response, len(_BODY))])

    assert body == _BODY


def test_request_headers_replace_any_accept_encoding_whatever_its_case() -> None:
    headers = bounded_request_headers({"accept-encoding": "br", "X-Key": "value"})

    assert headers.get_list("accept-encoding") == [ACCEPT_ENCODING]
    assert headers["x-key"] == "value"
    assert bounded_request_headers()["Accept-Encoding"] == ACCEPT_ENCODING


def test_the_decoder_refuses_to_be_fed_once_over_its_limit() -> None:
    decoder = BoundedDecoder("gzip", 10)
    assert decoder.feed(gzip.compress(_BODY)) == _BODY[:11]
    assert decoder.over

    with pytest.raises(ValueError, match="already over its limit"):
        decoder.feed(b"more")


def test_the_decoder_raises_its_own_error_outside_httpx() -> None:
    with pytest.raises(BodyDecodeError, match="was not offered"):
        BoundedDecoder("br", 1024)


def test_a_multi_member_gzip_body_decodes_every_member() -> None:
    encoded = gzip.compress(b"first ") + gzip.compress(b"second")

    assert _read(_streamed(encoded, "gzip"), 1024) == b"first second"


def test_a_multi_member_gzip_body_still_stops_one_byte_past_the_limit() -> None:
    encoded = gzip.compress(_BODY) + gzip.compress(_BODY)

    assert _read(_streamed(encoded, "gzip"), len(_BODY) + 10) == (_BODY + _BODY)[: len(_BODY) + 11]


def test_stray_bytes_after_a_gzip_body_are_refused() -> None:
    with pytest.raises(httpx.DecodingError, match="gzip response body is corrupt"):
        _read(_streamed(gzip.compress(b"x") + b"trailing junk", "gzip"), 1024)


def test_bytes_after_a_deflate_body_are_refused() -> None:
    with pytest.raises(httpx.DecodingError, match="data after its end"):
        _read(_streamed(zlib.compress(b"x") + b"trailing", "deflate"), 1024)


def _empty_stored_blocks(total: int) -> bytes:
    """A zlib stream of empty, non-final stored blocks: ``total`` bytes that decode to nothing."""
    empty_block = b"\x00\x00\x00\xff\xff"
    return b"\x78\x9c" + empty_block * (total // len(empty_block))


@pytest.mark.parametrize(
    ("encoding", "encoded"),
    [
        ("deflate", _empty_stored_blocks(4 * 1024 * 1024)),
        ("gzip", gzip.compress(b"") * (200 * 1024)),
    ],
)
def test_a_body_that_never_decodes_is_cut_off_by_its_compressed_size(
    encoding: str, encoded: bytes
) -> None:
    response = _streamed(encoded, encoding)

    outcome, peak = traced_peak(lambda: _read(response, 1000))

    assert isinstance(outcome, BodyTooLargeError)
    assert "compressed bytes for a 1000-byte limit" in str(outcome)
    assert peak < PEAK_BUDGET_BYTES


def _bomb_client() -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        return bomb_response(request, asynchronous=False)

    return httpx.Client(transport=BoundedBodyTransport(1000, httpx.MockTransport(handler)))


def test_the_bounded_transport_refuses_a_gzip_bomb_read_in_full() -> None:
    with _bomb_client() as client:
        outcome, peak = traced_peak(lambda: client.get("https://example.com/"))

    assert isinstance(outcome, BodyTooLargeError)
    assert isinstance(outcome, httpx.HTTPError)
    assert "1000-byte limit" in str(outcome)
    assert peak < PEAK_BUDGET_BYTES


def test_the_bounded_transport_hands_back_a_decoded_body_and_offers_only_gzip() -> None:
    sent: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.headers.get("accept-encoding"))
        return httpx.Response(
            200, headers={"content-encoding": "gzip"}, content=gzip.compress(_BODY)
        )

    transport = BoundedBodyTransport(len(_BODY), httpx.MockTransport(handler))
    with httpx.Client(transport=transport) as client:
        response = client.get("https://example.com/", headers={"accept-encoding": "br"})

    assert response.content == _BODY
    assert "content-encoding" not in response.headers
    assert sent == [ACCEPT_ENCODING]


def test_the_bounded_transport_refuses_an_encoding_it_cannot_bound() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-encoding": "br"}, content=b"x")

    transport = BoundedBodyTransport(1000, httpx.MockTransport(handler))
    with httpx.Client(transport=transport) as client:
        with pytest.raises(httpx.DecodingError, match="was not offered"):
            client.get("https://example.com/")


async def test_the_async_bounded_transport_refuses_a_gzip_bomb_read_in_full() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return bomb_response(request, asynchronous=True)

    transport = AsyncBoundedBodyTransport(1000, httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=transport) as client:
        outcome, peak = await async_traced_peak(lambda: client.get("https://example.com/"))

    assert isinstance(outcome, BodyTooLargeError)
    assert peak < PEAK_BUDGET_BYTES


async def test_the_async_bounded_transport_passes_a_body_within_the_limit() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-encoding": "deflate"}, content=zlib.compress(_BODY)
        )

    transport = AsyncBoundedBodyTransport(len(_BODY), httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=transport) as client:
        response = await client.get("https://example.com/")

    assert response.content == _BODY
