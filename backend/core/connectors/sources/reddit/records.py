"""Reddit listing row normalization."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from backend.core.connectors.sources.reddit.config import _REDDIT_BASE


def _unix_to_iso(value: Any) -> Optional[str]:
    if not isinstance(value, (int, float)) or value <= 0:
        return None
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc).isoformat()
    except (ValueError, OSError, OverflowError):
        return None


def _row_from_post(
    *,
    subreddit: str,
    sort: str,
    rank: int,
    post: dict[str, Any],
    synced_at: str,
) -> Optional[dict[str, Any]]:
    """Project a Reddit ``t3`` post into the DataTable row shape."""

    post_id = post.get("id")
    if not isinstance(post_id, str) or not post_id:
        return None
    permalink = post.get("permalink")
    full_permalink = (
        f"{_REDDIT_BASE}{permalink}"
        if isinstance(permalink, str) and permalink.startswith("/")
        else permalink
    )
    return {
        "subreddit": subreddit,
        "post_id": post_id,
        "sort": sort,
        "rank": rank,
        "title": post.get("title"),
        "author": post.get("author"),
        "created_utc": (
            int(post["created_utc"]) if isinstance(post.get("created_utc"), (int, float)) else None
        ),
        "created_iso": _unix_to_iso(post.get("created_utc")),
        "score": post.get("score"),
        "upvote_ratio": post.get("upvote_ratio"),
        "num_comments": post.get("num_comments"),
        "permalink": full_permalink,
        "url": post.get("url"),
        "selftext": post.get("selftext"),
        "is_self": bool(post.get("is_self", False)),
        "over_18": bool(post.get("over_18", False)),
        "stickied": bool(post.get("stickied", False)),
        "spoiler": bool(post.get("spoiler", False)),
        "domain": post.get("domain"),
        "flair_text": post.get("link_flair_text"),
        "synced_at": synced_at,
    }
