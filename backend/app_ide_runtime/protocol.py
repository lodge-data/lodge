"""HTTP protocol helpers for the browser IDE gateway."""

from __future__ import annotations

from http.cookies import SimpleCookie
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

COOKIE_NAME = "lodge_app_ide_session"
HOP_HEADERS = {
    b"connection",
    b"keep-alive",
    b"proxy-authenticate",
    b"proxy-authorization",
    b"te",
    b"trailer",
    b"transfer-encoding",
    b"upgrade",
}


def session_route(path: str) -> tuple[str, str] | None:
    parts = path.split("/")
    if len(parts) < 4 or parts[1] != "sessions":
        return None
    return parts[2], "/" + "/".join(parts[3:])


def cookie(headers: list[tuple[bytes, bytes]]) -> str | None:
    jar = SimpleCookie()
    for name, value in headers:
        if name.lower() == b"cookie":
            try:
                jar.load(value.decode("latin-1"))
            except ValueError:
                return None
    morsel = jar.get(COOKIE_NAME)
    return morsel.value if morsel is not None else None


def proxy_headers(
    headers: list[tuple[bytes, bytes]], *, internal_origin: bool = True
) -> list[tuple[bytes, bytes]]:
    result: list[tuple[bytes, bytes]] = []
    for name, value in headers:
        lowered = name.lower()
        if (
            lowered in HOP_HEADERS
            or lowered in {b"host", b"origin"}
            or lowered.startswith(b"sec-websocket-")
        ):
            continue
        if lowered == b"cookie":
            continue
        result.append((name, value))
    result.append((b"host", b"localhost"))
    if internal_origin:
        result.append((b"origin", b"http://localhost"))
    return result


def query_without_token(raw_query: bytes) -> str:
    return urlencode(
        [(key, value) for key, value in parse_qsl(raw_query.decode("latin-1")) if key != "tkn"]
    )


def query_with_token(raw_query: bytes, token: str) -> str:
    values = [(key, value) for key, value in parse_qsl(raw_query.decode("latin-1")) if key != "tkn"]
    values.append(("tkn", token))
    return urlencode(values)


def location_without_token(value: bytes) -> bytes:
    parsed = urlsplit(value.decode("latin-1"))
    query = urlencode([(key, item) for key, item in parse_qsl(parsed.query) if key != "tkn"])
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, parsed.fragment)).encode(
        "latin-1"
    )


def csp_with_parent(value: bytes | None, parent_origin: str | None) -> bytes:
    directives = [] if value is None else value.decode("latin-1").split(";")
    directives = [item.strip() for item in directives if item.strip()]
    directives = [item for item in directives if not item.lower().startswith("frame-ancestors")]
    # VS Code's extension host is a nested frame on this gateway origin.
    # Browsers check every ancestor: both that frame's editor and Lodge must match.
    ancestors = f"{parent_origin} 'self'" if parent_origin else "'none'"
    directives.append(f"frame-ancestors {ancestors}")
    return "; ".join(directives).encode("latin-1")


def normalize_origin(value: str | None) -> str | None:
    if value is None:
        return None
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("origin must be an absolute HTTP(S) origin")
    return f"{parsed.scheme}://{parsed.netloc}"


def bootstrap_html(session_id: str, nonce: str) -> bytes:
    return f"""<!doctype html><meta charset=utf-8><title>Opening editor</title>
<script nonce="{nonce}">
(async()=>{{
  const token=new URLSearchParams(location.hash.slice(1)).get('exchange_token');
  history.replaceState(null,'',location.pathname);
  if(!token) throw new Error('Missing editor exchange token');
  const response=await fetch('/sessions/{session_id}/exchange',{{
    method:'POST',credentials:'same-origin',headers:{{'content-type':'application/json'}},
    body:JSON.stringify({{exchange_token:token}})
  }});
  if(!response.ok) throw new Error('Editor session could not be opened');
  location.replace('/sessions/{session_id}/ide/?folder=%2Fworkspace');
}})().catch(()=>document.body.textContent='Editor session could not be opened.');
</script>""".encode("utf-8")


class RequestDisconnected(Exception):
    """The HTTP client left before its request body was complete."""


async def read_request_body(receive, maximum: int) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            raise RequestDisconnected
        if message["type"] != "http.request":
            raise ValueError("unexpected HTTP request event")
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > maximum:
            raise ValueError("request body too large")
        chunks.append(chunk)
        if not message.get("more_body", False):
            return b"".join(chunks)
