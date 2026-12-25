"""Read one Reddit post or comment thread through Reddit's authenticated API.

Reddit refuses anonymous JSON and API requests from cloud IPs (403), and page
scrapers time out, so an agent asked to judge a Reddit mention could see only
its title. A thread's Atom feed (``<permalink>/.rss``) is still served, so that
is the default path, paced by Reddit's rate-limit headers. A tenant that
registers a Reddit app (``reddit.client_id`` / ``reddit.client_secret`` in its
secrets) reads through ``oauth.reddit.com`` instead.

Only reddit.com post and comment permalinks are accepted, and the request
always goes to Reddit's API host, so the tool cannot be pointed elsewhere.
"""

from __future__ import annotations

import asyncio
import html
import re
import threading
import time
import uuid
from typing import Any

import httpx
from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException

from backend.core.agent.contracts import Tool

SECRET_CLIENT_ID = "reddit.client_id"
SECRET_CLIENT_SECRET = "reddit.client_secret"
_TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
_API_BASE = "https://oauth.reddit.com"
_WEB_BASE = "https://www.reddit.com"
_ATOM = "{http://www.w3.org/2005/Atom}"
_MAX_RATE_WAIT_SECONDS = 60.0
_USER_AGENT = "lodge:reddit-thread-reader:1.0 (by /u/lodge)"
_TIMEOUT = httpx.Timeout(20.0)
_MAX_COMMENTS = 12
_MAX_TEXT = 4_000
# /r/<sub>/comments/<post>[/<slug>[/<comment>]] -- the only shapes accepted.
_PERMALINK_RE = re.compile(
    r"^/r/(?P<sub>[A-Za-z0-9_]{2,21})/comments/(?P<post>[a-z0-9]{2,12})"
    r"(?:/(?P<slug>[^/?#]*)(?:/(?P<comment>[a-z0-9]{2,12}))?)?/?$"
)
_HOSTS = {"reddit.com", "www.reddit.com", "old.reddit.com", "new.reddit.com", "np.reddit.com"}

# Process-wide app-only token per client id: (token, expires_at).
_TOKENS: dict[str, tuple[str, float]] = {}
# Anonymous feed reads share one budget per process: Reddit allows very few
# per minute and says when the window resets. A thread lock, not an asyncio
# one: agent tools run on more than one event loop.
_FEED_GATE = threading.Lock()
_FEED_MIN_SPACING_SECONDS = 2.0
_feed_next_allowed = 0.0


def reddit_credentials(session: Any, tenant_id: uuid.UUID | None) -> tuple[str, str] | None:
    """The tenant's Reddit app credentials, or None when it has not set them."""
    if tenant_id is None:
        return None
    from backend.modules.tenants.secrets import get_secret

    client_id = get_secret(session, tenant_id=tenant_id, key=SECRET_CLIENT_ID)
    client_secret = get_secret(session, tenant_id=tenant_id, key=SECRET_CLIENT_SECRET)
    if client_id and client_secret:
        return client_id, client_secret
    return None


def reddit_api_path(url: str) -> tuple[str, str | None] | None:
    """(API path, focused comment id) for a Reddit post/comment link, else None."""
    match = re.match(r"^https?://([^/?#]+)(/[^?#]*)?", url.strip())
    if not match:
        return None
    host = match.group(1).lower()
    path = match.group(2) or "/"
    if host not in _HOSTS:
        return None
    permalink = _PERMALINK_RE.match(path)
    if not permalink:
        return None
    base = f"/r/{permalink['sub']}/comments/{permalink['post']}"
    comment = permalink["comment"]
    return (f"{base}/_/{comment}" if comment else base), comment


def _clip(text: Any) -> str:
    value = str(text or "")
    return value if len(value) <= _MAX_TEXT else value[:_MAX_TEXT] + " …(truncated)"


def _comment(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": data.get("id"),
        "author": data.get("author"),
        "score": data.get("score"),
        "body": _clip(data.get("body")),
        "created_utc": data.get("created_utc"),
    }


def summarize_thread(listing: Any, focused_comment: str | None) -> dict[str, Any]:
    """The post, the focused comment (if any) and the top comments."""
    if not isinstance(listing, list) or not listing:
        return {"error": "Reddit returned no thread for this link."}
    post_children = ((listing[0] or {}).get("data") or {}).get("children") or []
    post = (post_children[0] or {}).get("data") if post_children else None
    if not post:
        return {"error": "Reddit returned no post for this link."}
    comments: list[dict[str, Any]] = []
    focused = None
    for child in (((listing[1] if len(listing) > 1 else {}) or {}).get("data") or {}).get(
        "children"
    ) or []:
        if child.get("kind") != "t1":
            continue
        data = child.get("data") or {}
        if focused_comment and data.get("id") == focused_comment:
            focused = _comment(data)
        elif len(comments) < _MAX_COMMENTS:
            comments.append(_comment(data))
    return {
        "subreddit": post.get("subreddit_name_prefixed"),
        "title": post.get("title"),
        "author": post.get("author"),
        "created_utc": post.get("created_utc"),
        "score": post.get("score"),
        "num_comments": post.get("num_comments"),
        "permalink": f"https://www.reddit.com{post.get('permalink', '')}",
        "post_text": _clip(post.get("selftext")),
        "linked_url": post.get("url") if not post.get("is_self") else None,
        "focused_comment": focused,
        "top_comments": comments,
    }


async def _token(client: httpx.AsyncClient, client_id: str, client_secret: str) -> str:
    cached = _TOKENS.get(client_id)
    if cached and cached[1] > time.time() + 60:
        return cached[0]
    response = await client.post(
        _TOKEN_URL,
        data={"grant_type": "client_credentials"},
        auth=(client_id, client_secret),
        headers={"User-Agent": _USER_AGENT},
    )
    response.raise_for_status()
    body = response.json()
    token = str(body["access_token"])
    _TOKENS[client_id] = (token, time.time() + float(body.get("expires_in", 3600)))
    return token


def reddit_feed_path(url: str) -> str | None:
    """The thread's Atom feed path for a Reddit post/comment link, else None."""
    target = reddit_api_path(url)
    if target is None:
        return None
    path, comment = target
    base = path.split("/_/")[0]
    return f"{base}/c/{comment}/.rss" if comment else f"{base}/.rss"


def _html_text(value: str | None) -> str:
    text = re.sub(r"<br\s*/?>|</p>|</li>", "\n", html.unescape(value or ""))
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", text)).strip()


def summarize_feed(xml_text: str, focused_comment: str | None) -> dict[str, Any]:
    """Post, focused comment and comments from a thread's Atom feed."""
    try:
        root = ET.fromstring(xml_text)
    except (ET.ParseError, DefusedXmlException):
        return {"error": "Reddit returned an unreadable feed for this link."}
    post: dict[str, Any] | None = None
    focused = None
    comments: list[dict[str, Any]] = []
    for entry in root.findall(f"{_ATOM}entry"):
        entry_id = entry.findtext(f"{_ATOM}id") or ""
        author = (entry.findtext(f"{_ATOM}author/{_ATOM}name") or "").removeprefix("/u/")
        body = _clip(_html_text(entry.findtext(f"{_ATOM}content")))
        if entry_id.startswith("t3_") and post is None:
            link = entry.find(f"{_ATOM}link")
            post = {
                "title": entry.findtext(f"{_ATOM}title"),
                "author": author,
                "created": entry.findtext(f"{_ATOM}published") or entry.findtext(f"{_ATOM}updated"),
                "permalink": link.get("href") if link is not None else None,
                "post_text": body,
            }
        elif entry_id.startswith("t1_"):
            item = {"id": entry_id.removeprefix("t1_"), "author": author, "body": body}
            if focused_comment and item["id"] == focused_comment:
                focused = item
            elif len(comments) < _MAX_COMMENTS:
                comments.append(item)
    if post is None:
        return {"error": "Reddit returned no post for this link (removed or private)."}
    category = root.find(f"{_ATOM}category")
    return {
        "subreddit": category.get("label") if category is not None else None,
        **post,
        "focused_comment": focused,
        "top_comments": comments,
        "source": "reddit thread feed",
    }


def _reserve_feed_slot() -> float:
    """Seconds to wait before this request may go out; reserves the slot."""
    global _feed_next_allowed
    with _FEED_GATE:
        now = time.time()
        start = max(now, _feed_next_allowed)
        _feed_next_allowed = start + _FEED_MIN_SPACING_SECONDS
        return min(start - now, _MAX_RATE_WAIT_SECONDS)


def _note_feed_limits(response: httpx.Response) -> None:
    """Push the next slot past Reddit's reset once its window is spent."""
    global _feed_next_allowed
    reset = float(response.headers.get("x-ratelimit-reset") or 0)
    remaining = float(response.headers.get("x-ratelimit-remaining") or 1)
    if response.status_code == 429 or remaining < 1:
        with _FEED_GATE:
            _feed_next_allowed = max(_feed_next_allowed, time.time() + (reset or 30.0))


async def _read_feed(path: str) -> httpx.Response:
    """A paced feed request; waits out Reddit's window once when limited."""
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        response: httpx.Response | None = None
        for _attempt in range(2):
            await asyncio.sleep(_reserve_feed_slot())
            response = await client.get(f"{_WEB_BASE}{path}", headers={"User-Agent": _USER_AGENT})
            _note_feed_limits(response)
            if response.status_code != 429:
                break
        assert response is not None
        return response


class RedditThreadTool(Tool):
    """Read a Reddit post and its thread with the tenant's Reddit app."""

    def __init__(self, credentials: tuple[str, str] | None = None) -> None:
        self._client_id, self._client_secret = credentials or ("", "")

    def is_read_only(self) -> bool:
        return True

    def name(self) -> str:
        return "read_reddit_thread"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Read a Reddit post or comment thread through Reddit's API: the post's "
                "title, author, subreddit and full text, the linked comment when the URL "
                "points at one, and the top comments. Use this for any reddit.com link; "
                "plain web fetching of Reddit is blocked. Read-only."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "A reddit.com post or comment permalink.",
                    }
                },
                "required": ["url"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        url = str((tool_input or {}).get("url") or "")
        target = reddit_api_path(url)
        if target is None:
            return {"error": "Give a reddit.com post or comment link (…/r/<sub>/comments/<id>/…)."}
        path, focused = target
        try:
            if not self._client_id:
                response = await _read_feed(reddit_feed_path(url) or "")
                if response.status_code == 429:
                    return {"error": "Reddit is rate limiting reads right now; judge without it."}
                response.raise_for_status()
                return summarize_feed(response.text, focused)
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                token = await _token(client, self._client_id, self._client_secret)
                response = await client.get(
                    f"{_API_BASE}{path}",
                    params={"limit": 50, "depth": 2, "raw_json": 1},
                    headers={"Authorization": f"Bearer {token}", "User-Agent": _USER_AGENT},
                )
                response.raise_for_status()
                return summarize_thread(response.json(), focused)
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status in (401, 403):
                _TOKENS.pop(self._client_id, None)
                return {
                    "error": (
                        f"Reddit refused the request ({status}); "
                        "the post may be removed or private."
                    )
                }
            if status == 404:
                return {"error": "Reddit has no post at this link (deleted or wrong id)."}
            return {"error": f"Reddit returned {status}."}
        except httpx.HTTPError as exc:
            return {"error": f"Reddit is unreachable: {type(exc).__name__}"}


__all__ = [
    "RedditThreadTool",
    "SECRET_CLIENT_ID",
    "SECRET_CLIENT_SECRET",
    "reddit_api_path",
    "reddit_credentials",
    "reddit_feed_path",
    "summarize_feed",
    "summarize_thread",
]
