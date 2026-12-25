"""Reading an HTTP response body without letting its encoding outgrow a cap.

A byte cap on a response body has to apply to the decoded bytes. httpx decodes
``Content-Encoding`` on every ``iter_bytes()`` chunk with no limit on the
output, so a 64 KiB gzip read can become 64 MiB, and brotli or zstd can reach
gigabytes, before a caller's cap is ever checked. libcurl does the same inside
its transfer thread. These readers take the raw bytes and decode them here,
asking zlib for no more than the room left under the cap.

Only the encodings zlib can decode within a limit are offered to a server:
``gzip`` and ``deflate``. A response with anything else (``br``, ``zstd``, or
several encodings stacked) is refused. The httpx readers raise
``httpx.DecodingError`` for it, the same error httpx raises for a body it
cannot decode, so callers' existing ``httpx.HTTPError`` handling covers it.

Every request read through these helpers should carry
``bounded_request_headers(...)`` so a server does not pick an encoding that is
then refused.
"""

from __future__ import annotations

import contextlib
import zlib
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from typing import Any, Final, TypeVar

import httpx

#: The ``Accept-Encoding`` a bounded read offers.
ACCEPT_ENCODING: Final = "gzip, deflate"

_GZIP_WBITS: Final = zlib.MAX_WBITS | 16
_ZLIB_WBITS: Final = zlib.MAX_WBITS
_RAW_DEFLATE_WBITS: Final = -zlib.MAX_WBITS

T = TypeVar("T")


class BodyDecodeError(ValueError):
    """The body used an encoding that was not offered, or did not decode."""


def bounded_request_headers(headers: Mapping[str, str] | None = None) -> httpx.Headers:
    """``headers`` with ``Accept-Encoding`` replaced by the encodings a bounded read decodes."""
    merged = httpx.Headers(headers)
    merged["Accept-Encoding"] = ACCEPT_ENCODING
    return merged


def iter_bounded_body(response: httpx.Response, limit: int) -> Iterator[bytes]:
    """Yield the decoded body of a streamed ``response``, at most ``limit + 1`` bytes in all.

    The one byte past ``limit`` lets the caller tell a body that is exactly
    ``limit`` long from one that is longer: once the running total exceeds
    ``limit`` the body was too large, and iteration stops there without
    reading or decoding any more of it.
    """
    already_read = _already_read_body(response)
    if already_read is not None:
        if already_read:
            yield already_read[: limit + 1]
        return
    meter = _Meter.for_response(response, limit)
    for raw in response.iter_raw():
        chunk = meter.decode(raw)
        if chunk:
            yield chunk
        if meter.over:
            return


async def aiter_bounded_body(response: httpx.Response, limit: int) -> AsyncIterator[bytes]:
    """The async form of ``iter_bounded_body``, with the same ``limit + 1`` contract."""
    already_read = _already_read_body(response)
    if already_read is not None:
        if already_read:
            yield already_read[: limit + 1]
        return
    meter = _Meter.for_response(response, limit)
    async for raw in response.aiter_raw():
        chunk = meter.decode(raw)
        if chunk:
            yield chunk
        if meter.over:
            return


def read_bounded_body(response: httpx.Response, limit: int) -> bytes:
    """The whole decoded body of a streamed ``response``; ``BodyTooLargeError`` past ``limit``."""
    return _within_limit(response, b"".join(iter_bounded_body(response, limit)), limit)


async def aread_bounded_body(response: httpx.Response, limit: int) -> bytes:
    """The async form of ``read_bounded_body``."""
    body = b"".join([chunk async for chunk in aiter_bounded_body(response, limit)])
    return _within_limit(response, body, limit)


@contextlib.contextmanager
def stream_following_redirects(
    client: httpx.Client, method: str, url: str, **request_options: Any
) -> Iterator[httpx.Response]:
    """``client.stream(method, url, follow_redirects=True)``, closing each redirect unread.

    When httpx follows a redirect itself it reads the 3xx body in full,
    decoded with no limit, before the caller sees anything, so a bounded read
    of the final response comes too late for a bomb served as a redirect.
    Here each redirect is closed unread and its ``next_request`` sent in
    turn, up to the client's ``max_redirects``; the final response is yielded
    unread, for ``iter_bounded_body``. ``request_options`` are those of
    ``client.build_request``.
    """
    request = client.build_request(method, url, **request_options)
    history: list[httpx.Response] = []
    response = client.send(request, stream=True, follow_redirects=False)
    while response.next_request is not None:
        response.close()
        history.append(response)
        if len(history) > client.max_redirects:
            raise httpx.TooManyRedirects(
                "Exceeded maximum allowed redirects.", request=response.next_request
            )
        response = client.send(response.next_request, stream=True, follow_redirects=False)
    response.history = history
    try:
        yield response
    finally:
        response.close()


def bounded_error_text(response: httpx.Response, limit: int, *, sender: str) -> str:
    """An error response's body as text, or a note naming ``sender`` when it cannot be shown.

    For a caller that already has the status code: a body over ``limit``, or
    one that does not decode, becomes the message instead of a failure.
    """
    try:
        body = read_bounded_body(response, limit)
    except BodyTooLargeError:
        return f"the {sender}'s error body is larger than {limit} bytes"
    except httpx.HTTPError as exc:
        return f"the {sender}'s error body could not be read: {type(exc).__name__}"
    return body.decode(response.charset_encoding or "utf-8", errors="replace")


class CompressedBodyTooLargeError(BodyDecodeError):
    """The body sent far more compressed bytes than its decoded limit can account for."""


def _raw_input_limit(limit: int) -> int:
    """The compressed bytes a body within ``limit`` may need, with ample room to spare.

    deflate's worst case for incompressible data is 5 bytes per 64 KiB stored
    block, plus a header and trailer per gzip member. A stream that keeps
    sending bytes without producing output (bytes after the end, endless empty
    blocks) passes this long before it can hold a worker or fill memory.
    """
    return limit + limit // 64 + 64 * 1024


class BoundedDecoder:
    """Decode one response body into at most ``limit + 1`` bytes in all.

    The byte past ``limit`` tells a body that is exactly ``limit`` long from
    one that is longer: once ``over`` is true the body was too large and the
    caller stops feeding it. When output is cut short there, the rest of the
    chunk is left undecoded, so a caller that stops never pays for it.

    Use it directly only for a client other than httpx, with that client's own
    decoding turned off so ``feed`` receives the bytes as sent.
    """

    def __init__(self, content_encoding: str | None, limit: int) -> None:
        if limit < 0:
            raise ValueError("limit must not be negative")
        coding = (content_encoding or "identity").strip().lower()
        self._coding = "gzip" if coding == "x-gzip" else coding
        if self._coding not in {"identity", "gzip", "deflate"}:
            raise BodyDecodeError(
                f"the response used Content-Encoding {content_encoding!r}, which was not "
                f"offered ({ACCEPT_ENCODING}) and cannot be decoded within the size limit"
            )
        self._limit = limit
        self._produced = 0
        self._raw_seen = 0
        self._inflater = zlib.decompressobj(_GZIP_WBITS if self._coding == "gzip" else _ZLIB_WBITS)
        # deflate is sent both zlib-wrapped and raw in the wild. Until the
        # first bytes decode, a failure means "try raw" rather than "corrupt".
        self._deflate_undecided = self._coding == "deflate"

    @property
    def over(self) -> bool:
        """Whether the decoded total has passed ``limit``."""
        return self._produced > self._limit

    def feed(self, data: bytes) -> bytes:
        """The next decoded bytes of the body, never taking the total past ``limit + 1``."""
        if self.over:
            raise ValueError("the body is already over its limit; stop feeding it")
        room = self._limit + 1 - self._produced
        if self._coding == "identity":
            chunk = data[:room]
        else:
            self._raw_seen += len(data)
            if self._raw_seen > _raw_input_limit(self._limit):
                raise CompressedBodyTooLargeError(
                    f"the {self._coding} response body sent more than "
                    f"{_raw_input_limit(self._limit)} compressed bytes for a "
                    f"{self._limit}-byte limit"
                )
            chunk = self._inflate(data, room)
        self._produced += len(chunk)
        return chunk

    def _inflate(self, data: bytes, room: int) -> bytes:
        """Decode ``data`` into at most ``room`` bytes, across gzip member boundaries.

        A gzip body may hold several members back to back, each decoded in
        turn. Anything else after the end of the stream (stray bytes after a
        gzip member, or any bytes after a deflate stream) is refused rather
        than kept in memory unread.
        """
        out = b""
        while True:
            if self._inflater.eof:
                data = self._inflater.unused_data + data
                if not data:
                    return out
                if self._coding != "gzip":
                    raise BodyDecodeError("the deflate response body has data after its end")
                self._inflater = zlib.decompressobj(_GZIP_WBITS)
            out += self._decompress(data, room - len(out))
            data = b""
            if not self._inflater.eof or len(out) >= room:
                return out

    def _decompress(self, data: bytes, max_out: int) -> bytes:
        # ``max_out`` is at least 1 here: zlib reads a ``max_length`` of 0 as
        # "no limit", and every caller stops once the room is used up.
        try:
            decoded = self._inflater.decompress(data, max_out)
        except zlib.error as error:
            if not self._deflate_undecided:
                raise BodyDecodeError(f"the {self._coding} response body is corrupt") from error
            self._deflate_undecided = False
            self._inflater = zlib.decompressobj(_RAW_DEFLATE_WBITS)
            return self._decompress(data, max_out)
        if data:
            self._deflate_undecided = False
        return decoded


class BodyTooLargeError(httpx.DecodingError):
    """A response body decoded past the limit its reader allows."""


#: A transport's cap: one size for every request, or one chosen per request.
BodyLimit = int | Callable[[httpx.Request], int]


class BoundedBodyTransport(httpx.BaseTransport):
    """A transport whose responses are decoded here, never past ``limit`` bytes.

    For clients that read whole bodies (``client.get(...).json()``): httpx
    reads and decodes the body inside ``send()``, so a cap the caller checks
    afterwards is too late. Responses leave this transport already decoded,
    with ``Content-Encoding`` removed, and reading more than the limit in
    decoded bytes raises ``BodyTooLargeError`` (an ``httpx.HTTPError``).
    ``limit`` may be a function of the request, for a client whose endpoints
    answer with bodies of very different sizes.

    A client given ``transport=`` ignores its own ``verify``, ``cert``,
    ``http2``, ``limits`` and ``proxy`` arguments, so pass those to
    ``httpx.HTTPTransport`` and hand that in as ``transport`` here.
    """

    def __init__(self, limit: BodyLimit, transport: httpx.BaseTransport | None = None) -> None:
        self._limit = limit
        self._transport = transport if transport is not None else httpx.HTTPTransport()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        request.headers["Accept-Encoding"] = ACCEPT_ENCODING
        response = self._transport.handle_request(request)
        try:
            meter = _Meter.for_transport(response, request, self._limit)
        except httpx.DecodingError:
            response.close()
            raise
        if not isinstance(response.stream, httpx.SyncByteStream):
            response.close()
            raise TypeError("BoundedBodyTransport needs a transport with a sync stream")
        return _decoded_response(response, _BoundedSyncStream(response.stream, meter))

    def close(self) -> None:
        self._transport.close()


class AsyncBoundedBodyTransport(httpx.AsyncBaseTransport):
    """The async form of ``BoundedBodyTransport``."""

    def __init__(self, limit: BodyLimit, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._limit = limit
        self._transport = transport if transport is not None else httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        request.headers["Accept-Encoding"] = ACCEPT_ENCODING
        response = await self._transport.handle_async_request(request)
        try:
            meter = _Meter.for_transport(response, request, self._limit)
        except httpx.DecodingError:
            await response.aclose()
            raise
        if not isinstance(response.stream, httpx.AsyncByteStream):
            await response.aclose()
            raise TypeError("AsyncBoundedBodyTransport needs a transport with an async stream")
        return _decoded_response(response, _BoundedAsyncStream(response.stream, meter))

    async def aclose(self) -> None:
        await self._transport.aclose()


class _BoundedSyncStream(httpx.SyncByteStream):
    def __init__(self, raw: httpx.SyncByteStream, meter: _Meter) -> None:
        self._raw = raw
        self._meter = meter

    def __iter__(self) -> Iterator[bytes]:
        for raw in self._raw:
            chunk = self._meter.decode_or_raise(raw)
            if chunk:
                yield chunk

    def close(self) -> None:
        self._raw.close()


class _BoundedAsyncStream(httpx.AsyncByteStream):
    def __init__(self, raw: httpx.AsyncByteStream, meter: _Meter) -> None:
        self._raw = raw
        self._meter = meter

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for raw in self._raw:
            chunk = self._meter.decode_or_raise(raw)
            if chunk:
                yield chunk

    async def aclose(self) -> None:
        await self._raw.aclose()


class _Meter:
    """A ``BoundedDecoder`` for one httpx response, raising httpx's own errors."""

    def __init__(self, content_encoding: str | None, limit: int, request: httpx.Request) -> None:
        self._limit = limit
        self._request = request
        self._decoder = self._mapped(lambda: BoundedDecoder(content_encoding, limit))

    @classmethod
    def for_response(cls, response: httpx.Response, limit: int) -> _Meter:
        return cls(response.headers.get("content-encoding"), limit, response.request)

    @classmethod
    def for_transport(
        cls, response: httpx.Response, request: httpx.Request, limit: BodyLimit
    ) -> _Meter:
        cap = limit(request) if callable(limit) else limit
        return cls(response.headers.get("content-encoding"), cap, request)

    @property
    def over(self) -> bool:
        """Whether the decoded total has passed ``limit``."""
        return self._decoder.over

    def decode(self, raw: bytes) -> bytes:
        return self._mapped(lambda: self._decoder.feed(raw))

    def decode_or_raise(self, raw: bytes) -> bytes:
        chunk = self.decode(raw)
        if self.over:
            raise _too_large(self._request, self._limit)
        return chunk

    def _mapped(self, action: Callable[[], T]) -> T:
        """``action()``, with a ``BodyDecodeError`` raised as the httpx error it stands for."""
        try:
            return action()
        except CompressedBodyTooLargeError as error:
            raise BodyTooLargeError(str(error), request=self._request) from error
        except BodyDecodeError as error:
            raise httpx.DecodingError(str(error), request=self._request) from error


def _too_large(request: httpx.Request, limit: int) -> BodyTooLargeError:
    return BodyTooLargeError(
        f"the response body from {request.url.host} is larger than the {limit}-byte limit",
        request=request,
    )


def _within_limit(response: httpx.Response, body: bytes, limit: int) -> bytes:
    if len(body) > limit:
        raise _too_large(response.request, limit)
    return body


def _decoded_response(
    response: httpx.Response, stream: httpx.SyncByteStream | httpx.AsyncByteStream
) -> httpx.Response:
    """``response`` with its body replaced by ``stream``, which yields decoded bytes."""
    encoded = "content-encoding" in response.headers
    dropped = {b"content-encoding", b"content-length"} if encoded else set()
    headers = [(key, value) for key, value in response.headers.raw if key.lower() not in dropped]
    return httpx.Response(
        response.status_code,
        headers=headers,
        stream=stream,
        extensions=response.extensions,
    )


def _already_read_body(response: httpx.Response) -> bytes | None:
    """The body httpx already read and decoded in full, or None for an unread stream.

    A response built from in-memory bytes, or one a caller read without
    ``stream=True``, holds its decoded body already, so there is nothing left
    to bound. httpx's own ``iter_bytes`` serves such a response the same way.
    """
    try:
        return response.content
    except httpx.ResponseNotRead:
        return None


__all__ = [
    "ACCEPT_ENCODING",
    "AsyncBoundedBodyTransport",
    "BodyDecodeError",
    "BodyLimit",
    "BodyTooLargeError",
    "BoundedBodyTransport",
    "CompressedBodyTooLargeError",
    "BoundedDecoder",
    "aiter_bounded_body",
    "aread_bounded_body",
    "bounded_error_text",
    "bounded_request_headers",
    "iter_bounded_body",
    "read_bounded_body",
    "stream_following_redirects",
]
