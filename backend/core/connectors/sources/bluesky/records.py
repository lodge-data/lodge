"""Bluesky feed item row normalization."""

from __future__ import annotations

from typing import Any, Optional


def _stringify(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return str(value)


def _extract_reply_refs(reply: Any) -> tuple[Optional[str], Optional[str]]:
    """Return (root_uri, parent_uri) from a feed item's reply block."""

    if not isinstance(reply, dict):
        return None, None
    root = reply.get("root")
    parent = reply.get("parent")
    root_uri = root.get("uri") if isinstance(root, dict) else None
    parent_uri = parent.get("uri") if isinstance(parent, dict) else None
    return (
        root_uri if isinstance(root_uri, str) else None,
        parent_uri if isinstance(parent_uri, str) else None,
    )


def _extract_embed(embed: Any) -> tuple[Optional[str], Optional[str]]:
    """Return (embed_type, external_url) for the post's primary embed."""

    if not isinstance(embed, dict):
        return None, None
    embed_type = embed.get("$type")
    if not isinstance(embed_type, str):
        return None, None
    external_url: Optional[str] = None
    if embed_type == "app.bsky.embed.external#view":
        external = embed.get("external")
        if isinstance(external, dict):
            url = external.get("uri")
            if isinstance(url, str):
                external_url = url
    return embed_type, external_url


def _row_from_feed_item(
    *,
    handle: str,
    item: dict[str, Any],
    synced_at: str,
) -> Optional[dict[str, Any]]:
    """Project a Bluesky feed item into the DataTable row shape."""

    post = item.get("post")
    if not isinstance(post, dict):
        return None
    post_uri = post.get("uri")
    if not isinstance(post_uri, str) or not post_uri:
        return None
    record_raw = post.get("record")
    record: dict[str, Any] = record_raw if isinstance(record_raw, dict) else {}
    author_raw = post.get("author")
    author: dict[str, Any] = author_raw if isinstance(author_raw, dict) else {}
    langs_raw = record.get("langs")
    langs_joined = (
        ", ".join(str(lang) for lang in langs_raw)
        if isinstance(langs_raw, list) and langs_raw
        else None
    )
    reply_root, reply_parent = _extract_reply_refs(record.get("reply"))
    embed_type, embed_url = _extract_embed(post.get("embed"))
    return {
        "handle": handle,
        "post_uri": post_uri,
        "cid": _stringify(post.get("cid")),
        "author_did": _stringify(author.get("did")),
        "author_handle": _stringify(author.get("handle")),
        "author_display_name": _stringify(author.get("displayName")),
        "text": _stringify(record.get("text")),
        "created_at": _stringify(record.get("createdAt")),
        "indexed_at": _stringify(post.get("indexedAt")),
        "reply_root_uri": reply_root,
        "reply_parent_uri": reply_parent,
        "embed_type": embed_type,
        "embed_external_url": embed_url,
        "langs": langs_joined,
        "like_count": post.get("likeCount"),
        "repost_count": post.get("repostCount"),
        "reply_count": post.get("replyCount"),
        "quote_count": post.get("quoteCount"),
        "synced_at": synced_at,
    }
