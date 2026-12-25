"""Authenticated publishing on selected feeds and revision-checked Wikidata labels."""

import re
from datetime import UTC, datetime

import httpx

from backend.core.connectors.providers.collaboration_writeback import ReviewedCreate, required
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteField,
    WriteRecordType,
    register_writer,
)
from backend.core.connectors.writers.tenant_http import tenant_request

USER_AGENT = "LodgeConnectorBot/1.0 (+https://lodgelabs.ai)"


def headers(connection):
    token = connection.secrets.get("publishing_token")
    if not token:
        raise ConnectorWriteError("Configure a publishing access token for this connection.")
    return {"Authorization": "Bearer " + token, "User-Agent": USER_AGENT}


class BlueskyWriter(ReviewedCreate):
    connector_type = "bluesky"
    record_types = (
        WriteRecordType(
            "Post", ("create",), ("uri", "cid"), fields=(required("text", "Post text."),)
        ),
    )

    def write(self, context, *, record_type, operation, record, request_id):
        conn = self._connection(context)
        auth = headers(conn)
        base = "https://bsky.social/xrpc/"
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            reply = client.get(base + "com.atproto.server.getSession", headers=auth)
            if reply.status_code != 200:
                raise ConnectorWriteError("Replace the Bluesky publishing session token.")
            session = reply.json()
        handle = session.get("handle", "").lower()
        did = session.get("did")
        if not did or handle not in {v.lower().lstrip("@") for v in conn.config.get("handles", [])}:
            raise ConnectorWriteError("The publishing account must be a selected Bluesky handle.")
        result = tenant_request(
            "Bluesky",
            "POST",
            base + "com.atproto.repo.createRecord",
            headers=auth,
            json_body={
                "repo": did,
                "collection": "app.bsky.feed.post",
                "record": {
                    "$type": "app.bsky.feed.post",
                    "text": record["text"],
                    "createdAt": datetime.now(UTC).isoformat(),
                },
            },
            before_send=context.before_write,
        )
        data = result.payload
        if (
            result.status_code != 200
            or not isinstance(data, dict)
            or not str(data.get("uri", "")).startswith(f"at://{did}/app.bsky.feed.post/")
            or not data.get("cid")
        ):
            raise ConnectorWriteError(
                f"Bluesky did not confirm publication (HTTP {result.status_code})."
            )
        return {"uri": data["uri"], "cid": data["cid"]}


class RedditWriter(ReviewedCreate):
    connector_type = "reddit"
    record_types = (
        WriteRecordType(
            "Post",
            ("create",),
            ("name", "url"),
            fields=(
                required("subreddit", "Selected subreddit."),
                required("title", "Post title."),
                required("text", "Post text."),
            ),
        ),
    )

    def write(self, context, *, record_type, operation, record, request_id):
        conn = self._connection(context)
        sr = record["subreddit"].lower()
        if sr not in {v.lower().removeprefix("r/") for v in conn.config.get("subreddits", [])}:
            raise ConnectorWriteError("Choose a selected subreddit.")
        auth = headers(conn)
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            if context.before_write:
                context.before_write()
            reply = client.post(
                "https://oauth.reddit.com/api/submit",
                headers=auth,
                data={
                    "api_type": "json",
                    "kind": "self",
                    "sr": sr,
                    "title": record["title"],
                    "text": record["text"],
                },
            )
        if reply.status_code != 200:
            raise ConnectorWriteError(f"Reddit returned HTTP {reply.status_code}.")
        result = reply.json().get("json", {})
        data = result.get("data") or {}
        if result.get("errors") != [] or not data.get("name"):
            raise ConnectorWriteError(
                "Reddit did not confirm publication.",
                provider_details={"errors": result.get("errors")},
            )
        return {"name": data["name"], "url": data.get("url")}


class WikidataWriter(ReviewedCreate):
    connector_type = "wikidata"
    record_types = (
        WriteRecordType(
            "Label",
            ("update",),
            ("item", "language", "revision"),
            fields=tuple(
                WriteField(k, v, required_for=("update",))
                for k, v in (
                    ("item", "Selected Q identifier."),
                    ("language", "Label language."),
                    ("revision", "Reviewed revision number."),
                    ("label", "New label."),
                )
            ),
        ),
    )

    def validate(self, record_type, operation, record):
        super().validate(record_type, operation, record)
        if not (
            re.fullmatch(r"Q[1-9][0-9]{0,9}", record["item"])
            and re.fullmatch(r"[a-z]{2}[a-z0-9-]*", record["language"])
            and re.fullmatch(r"[1-9][0-9]*", record["revision"])
        ):
            raise ConnectorWriteError("Provide an item, label language and reviewed revision.")

    def write(self, context, *, record_type, operation, record, request_id):
        conn = self._connection(context)
        item, language = record["item"], record["language"]
        if item not in conn.config.get("editable_items", []):
            raise ConnectorWriteError("Select the item in this connection's editable items.")
        auth = headers(conn)
        auth["If-Match"] = '"' + record["revision"] + '"'
        result = tenant_request(
            "Wikidata",
            "PUT",
            f"https://www.wikidata.org/w/rest.php/wikibase/v1/entities/items/{item}/labels/{language}",
            headers=auth,
            json_body={"label": record["label"]},
            before_send=context.before_write,
        )
        if (
            result.status_code not in (200, 201)
            or result.payload != record["label"]
            or not result.headers.get("ETag")
        ):
            raise ConnectorWriteError(
                f"Wikidata did not confirm the new label (HTTP {result.status_code})."
            )
        return {"item": item, "language": language, "revision": result.headers["ETag"].strip('"')}


for writer in (BlueskyWriter(), RedditWriter(), WikidataWriter()):
    register_writer(writer)
