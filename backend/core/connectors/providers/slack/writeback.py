"""Slack messages as a registered connector writer.

A message goes to a channel, or directly to a person resolved by Slack user ID
or email. People in ``copy`` are @mentioned; when the message goes directly to
a person, they are added to the conversation (a group DM) so the mention
reaches them. An update edits a message this connection posted, keyed by its
channel and ``ts``.

Writes use the connection's bot token (``xoxb-``), so messages come from the
Slack app, not a person. Slack has no idempotency key for posting: the receipt
prevents a second post once Slack confirmed one, and every post carries the
receipt id in its message metadata for audit.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from backend.core.connectors.providers.slack.buttons import (
    message_blocks,
    validate_buttons,
)
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    WriteField,
    WriteRecordType,
    record_digest,
    register_writer,
)
from backend.core.connectors.writers.connection import retire_rejected_token, write_connection
from backend.core.connectors.writers.http import (
    ProviderResponse,
    provider_error,
    provider_request,
)
from backend.modules.communications.email_sender import is_email_shaped

API = "https://slack.com/api"
REQUEST_ID_HEADERS = ("x-slack-req-id",)
# Slack truncates text past 40,000 characters; Lodge refuses rather than lose the tail.
MAX_TEXT = 40_000
MAX_COPY = 50

_CHANNEL = re.compile(r"[CGD][A-Z0-9]{2,}")
_USER_ID = re.compile(r"[UW][A-Z0-9]{2,}")
_TS = re.compile(r"[0-9]+\.[0-9]+")
_ERROR_CODE = re.compile(r"[a-z_]{1,64}")
_REVOKED = {"invalid_auth", "token_revoked", "token_expired", "account_inactive", "not_authed"}
_FIELDS = {
    "create": {"channel", "user", "text", "thread_ts", "copy", "buttons"},
    "update": {"channel", "ts", "text", "copy"},
}


def escape_text(value: str) -> str:
    """Slack's control-character escaping for text that is data, not markup."""
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def is_channel_id(value: str) -> bool:
    """Whether ``value`` addresses a Slack conversation (channel, private channel, or DM)."""
    return bool(_CHANNEL.fullmatch(value))


def _person(value: Any, label: str) -> str:
    if not isinstance(value, str) or not (
        _USER_ID.fullmatch(value) or is_email_shaped(value.strip())
    ):
        raise ConnectorWriteError(f"{label} must be a Slack user ID (U…) or an email address.")
    return value.strip()


def _copy_list(record: dict[str, Any]) -> list[str]:
    raw = record.get("copy")
    if raw in (None, ""):
        return []
    if not isinstance(raw, list) or len(raw) > MAX_COPY:
        raise ConnectorWriteError(f"copy must be a list of at most {MAX_COPY} people.")
    people = [_person(item, "Each copied person") for item in raw if item not in (None, "")]
    if len(set(people)) != len(people):
        raise ConnectorWriteError("copy lists the same person more than once.")
    return people


class SlackWriter:
    connector_type = "slack"
    record_types: tuple[WriteRecordType, ...] = (
        WriteRecordType(
            name="Message",
            label="Slack message",
            operations=("create", "update"),
            output_fields=("channel", "ts"),
            fields=(
                WriteField(
                    "channel",
                    "Channel ID (C…) to post in. For an update, the channel of the message.",
                    required_for=("update",),
                ),
                WriteField(
                    "user",
                    "Slack user ID or email of the person to message directly.",
                    operations=("create",),
                    label="Person",
                ),
                WriteField("text", "Message text.", required_for=("create", "update")),
                WriteField(
                    "thread_ts",
                    "Reply in the thread that starts at this message ts.",
                    operations=("create",),
                    label="Reply in thread",
                ),
                WriteField(
                    "copy",
                    "Slack user IDs or emails to @mention.",
                    kind="list",
                    label="Copy (mention)",
                ),
                WriteField(
                    "buttons",
                    "Up to five buttons that run a Lodge action as the person who clicks: "
                    "label, action, record, values, and the inputs to ask for.",
                    kind="json",
                    operations=("create",),
                    label="Buttons",
                ),
                WriteField(
                    "ts",
                    "Timestamp of the message to edit.",
                    required_for=("update",),
                    operations=("update",),
                    label="Message to edit",
                ),
            ),
        ),
    )

    @staticmethod
    def escape_input(value: str) -> str:
        """Show inserted data as text: Slack reads <...> as mentions and links."""
        return escape_text(value)

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        unknown = set(record) - _FIELDS[operation]
        if unknown:
            raise ConnectorWriteError(
                f"A Slack message {operation} does not accept {', '.join(sorted(unknown))}."
            )
        text = record.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ConnectorWriteError("A Slack message requires text.")
        copied = _copy_list(record)
        if len(text) + 24 * len(copied) > MAX_TEXT:
            raise ConnectorWriteError(f"Slack messages are limited to {MAX_TEXT} characters.")
        validate_buttons(record.get("buttons"))
        channel = record.get("channel")
        if channel not in (None, "") and (
            not isinstance(channel, str) or not _CHANNEL.fullmatch(channel)
        ):
            raise ConnectorWriteError("channel must be a Slack channel ID (C…, G…, or D…).")
        if operation == "update":
            if not channel:
                raise ConnectorWriteError("Editing a Slack message requires its channel.")
            if not isinstance(record.get("ts"), str) or not _TS.fullmatch(record["ts"]):
                raise ConnectorWriteError("Editing a Slack message requires its ts.")
            return
        has_user = record.get("user") not in (None, "")
        if bool(channel) == has_user:
            raise ConnectorWriteError("Send the message to a channel or to a person, not both.")
        if has_user:
            _person(record["user"], "user")
        thread = record.get("thread_ts")
        if thread not in (None, "") and (not isinstance(thread, str) or not _TS.fullmatch(thread)):
            raise ConnectorWriteError("thread_ts must be a Slack message timestamp.")

    def receipt_key(
        self,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        target_key: str,
        request_key: str,
    ) -> str:
        # Every request is its own message. An edit is keyed by the message and
        # the edit's content, so the next reviewed edit is a new write.
        if operation == "update":
            return f"{record['channel']}:{record['ts']}:{record_digest(record)[:16]}"
        return request_key

    def account_identity(self, context: WriteContext) -> str:
        token, workspace = bot_token(context, "read")
        team = call_slack(context, token, "auth.test")["team_id"]
        if workspace and team != workspace:
            raise ConnectorWriteError(
                "The Slack token belongs to a different workspace than this connection."
            )
        return f"slack:{team}"

    def write(
        self,
        context: WriteContext,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        token, _ = bot_token(context, f"slack.Message.{operation}")
        copied = [_user_id(context, token, person) for person in _copy_list(record)]
        text = record["text"]
        if copied:
            text += "\ncc " + " ".join(f"<@{user}>" for user in copied)
        if operation == "update":
            data = call_slack(
                context,
                token,
                "chat.update",
                # Without blocks Slack keeps the old ones, buttons included.
                {
                    "channel": record["channel"],
                    "ts": record["ts"],
                    "text": text,
                    "blocks": [],
                },
                before_send=context.before_write,
            )
            return {"channel": data["channel"], "ts": data["ts"]}
        channel = record.get("channel")
        if not channel:
            people = [_user_id(context, token, record["user"]), *copied]
            opened = call_slack(context, token, "conversations.open", {"users": ",".join(people)})
            channel = opened["channel"]["id"]
        body: dict[str, Any] = {
            "channel": channel,
            "text": text,
            "metadata": {
                "event_type": "lodge_connector_write",
                "event_payload": {"request_id": request_id},
            },
        }
        if record.get("buttons"):
            body["blocks"] = message_blocks(
                text,
                record["buttons"],
                tenant_id=context.tenant_id,
                connector_id=uuid.UUID(str(context.connector_id)),
                receipt_id=uuid.UUID(request_id),
            )
        if record.get("thread_ts"):
            body["thread_ts"] = record["thread_ts"]
        data = call_slack(
            context, token, "chat.postMessage", body, before_send=context.before_write
        )
        return {"channel": data["channel"], "ts": data["ts"]}


def bot_token(context: WriteContext, action: str) -> tuple[str, str]:
    connection = write_connection(context, "slack", action)
    token = connection.secrets.get("access_token")
    if not isinstance(token, str) or not token.startswith("xoxb-"):
        raise ConnectorWriteError(
            "Slack writes need the Slack app's bot token (xoxb-). Update this connection's "
            "access token, then retry."
        )
    return token, str(connection.config.get("workspace_id") or "")


def _user_id(context: WriteContext, token: str, person: str) -> str:
    if _USER_ID.fullmatch(person):
        return person
    data = call_slack(context, token, "users.lookupByEmail", params={"email": person})
    return data["user"]["id"]


def call_slack(
    context: WriteContext,
    token: str,
    method: str,
    body: dict[str, Any] | None = None,
    *,
    params: dict[str, Any] | None = None,
    before_send: Any = None,
) -> dict[str, Any]:
    response = provider_request(
        "Slack",
        "POST" if body is not None else "GET",
        f"{API}/{method}",
        token=token,
        json_body=body,
        params=params,
        before_send=before_send,
    )
    payload = response.payload
    if response.status_code == 200 and isinstance(payload, dict) and payload.get("ok") is True:
        return payload
    raise _slack_error(context, token, method, response)


def _slack_error(
    context: WriteContext, token: str, method: str, response: ProviderResponse
) -> ConnectorWriteError:
    payload = response.payload if isinstance(response.payload, dict) else {}
    code = payload.get("error")
    code = code if isinstance(code, str) and _ERROR_CODE.fullmatch(code) else None
    if code in _REVOKED or response.status_code == 401:
        retire_rejected_token(context, token)
    if code == "users_not_found":
        message = "No Slack user has that email address."
    elif code in {"not_in_channel", "channel_not_found"}:
        message = "The Slack app is not in that channel. Invite it, then retry."
    elif code == "cant_update_message":
        message = "Slack only lets this connection edit messages it posted."
    elif code == "missing_scope":
        needed = payload.get("needed")
        message = "The Slack app is missing a permission" + (
            f" ({needed})." if isinstance(needed, str) else "."
        )
    else:
        message = f"Slack rejected {method}" + (f": {code}." if code else ".")
    return provider_error(
        "Slack", response, message, references=response.references(REQUEST_ID_HEADERS)
    )


register_writer(SlackWriter())
