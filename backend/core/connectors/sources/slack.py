"""Read selected Slack channels and complete thread replies into a governed table."""

import re
from http import HTTPStatus
from urllib.parse import urlencode

from backend.core.connectors.sources.collaboration_api import (
    CollaborationSource,
    collaboration_spec,
    continuation,
    identifiers,
    object_rows,
    required_text,
    with_context,
)
from backend.core.connectors.sources.errors import ConnectorError, ConnectorErrorKind
from backend.core.connectors.sources.manufacturing_api import ManufacturingApiError, ReadOnlyApi
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, SetupGuide

#: Bot scopes the connection needs, with what each is for.
READ_SCOPES = {
    "channels:history": "read public channels",
    "groups:history": "read private channels",
}
#: Bot scopes that let Lodge show channel names. Without them the channels
#: still sync: Lodge shows their IDs and a warning names the scope to add.
NAME_SCOPES = {
    "channels:read": "see public channel names",
    "groups:read": "see private channel names",
}
WRITE_SCOPES = {
    "chat:write": "post and edit messages",
    "im:write": "message a person directly",
    "mpim:write": "message a person with others copied",
    "users:read": "look up people",
    "users:read.email": "find people by email",
}


def missing_scope_message(token: str, granted: set[str], channels: list[str]) -> str | None:
    """The fix for scopes a Slack token lacks, or None when it has them all."""
    needed = {"channels:history"} if any(c.startswith("C") for c in channels) else set()
    if any(channel.startswith("G") for channel in channels):
        needed.add("groups:history")
    if token.startswith("xoxb-"):
        needed |= set(WRITE_SCOPES)
    missing = sorted(needed - granted)
    if not missing:
        return None
    uses = {**READ_SCOPES, **WRITE_SCOPES}
    listed = "; ".join(f"{scope} (to {uses[scope]})" for scope in missing)
    return (
        f"The Slack app is missing {listed}. In api.slack.com/apps, open the app, go to "
        "OAuth & Permissions, add these under Bot Token Scopes, click Reinstall to "
        "Workspace, then paste the new Bot User OAuth Token here."
    )


_TOKEN_FIX = (
    "Slack rejected this token. Paste the current Bot User OAuth Token from your Slack app's "
    "OAuth & Permissions page (it starts with xoxb-)."
)
#: Plain fixes for Slack errors Lodge recognizes; any other code stays generic.
FIXES = {
    "invalid_auth": _TOKEN_FIX,
    "not_authed": _TOKEN_FIX,
    "token_revoked": _TOKEN_FIX,
    "token_expired": _TOKEN_FIX,
    "account_inactive": _TOKEN_FIX,
}
#: Slack errors that refuse one channel, not the token or the workspace.
CHANNEL_REFUSALS = {
    "not_in_channel": (
        "The Slack app is not in this channel. In Slack, open the channel and type "
        "/invite @ followed by the app's name, or remove the channel from this connection."
    ),
    "channel_not_found": (
        "Slack cannot find this channel, or the app cannot see it. It may have been "
        "deleted, or the app was removed from it. Invite the app to the channel, or "
        "remove the channel from this connection."
    ),
}


#: Warning code for channels Lodge could read but not name.
CHANNEL_NAMES_UNAVAILABLE = "slack_channel_names_unavailable"
_HIDDEN_CHANNEL = "Slack did not give its name because the app cannot see the channel."


class SlackChannelRefused(ManufacturingApiError):
    """Slack refused one channel; the token and the workspace still work."""

    def __init__(self, code: str) -> None:
        super().__init__(CHANNEL_REFUSALS[code], status=HTTPStatus.FORBIDDEN)


class SlackChannelsUnreadable(ManufacturingApiError):
    """Lodge is in none of the chosen channels. Inviting it to one fixes this, in Slack."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status=HTTPStatus.FORBIDDEN)


class SlackApi(ReadOnlyApi):
    def get(self, url):
        return self.get_with_headers(url)[0]

    def get_with_headers(self, url):
        payload, headers = super().get_with_headers(url)
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            code = payload.get("error") if isinstance(payload, dict) else None
            # Never echo provider error bodies or unknown error values containing secrets.
            status = (
                {
                    "invalid_auth": HTTPStatus.UNAUTHORIZED,
                    "token_revoked": HTTPStatus.UNAUTHORIZED,
                    "token_expired": HTTPStatus.UNAUTHORIZED,
                    "account_inactive": HTTPStatus.UNAUTHORIZED,
                    "not_authed": HTTPStatus.UNAUTHORIZED,
                    "missing_scope": HTTPStatus.FORBIDDEN,
                    "not_in_channel": HTTPStatus.FORBIDDEN,
                    "channel_not_found": HTTPStatus.FORBIDDEN,
                    "not_allowed_token_type": HTTPStatus.FORBIDDEN,
                    "ratelimited": HTTPStatus.TOO_MANY_REQUESTS,
                    "internal_error": HTTPStatus.SERVICE_UNAVAILABLE,
                    "fatal_error": HTTPStatus.SERVICE_UNAVAILABLE,
                    "service_unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
                }.get(code, HTTPStatus.BAD_REQUEST)
                if isinstance(code, str)
                else HTTPStatus.BAD_REQUEST
            )
            if code in CHANNEL_REFUSALS:
                raise SlackChannelRefused(code)
            fix = FIXES.get(code) if isinstance(code, str) else None
            needed = payload.get("needed")
            if (
                code == "missing_scope"
                and isinstance(needed, str)
                and re.fullmatch(r"[a-z:._,]{1,200}", needed)
            ):
                fix = (
                    f"The Slack app is missing {payload['needed']}. In api.slack.com/apps, open "
                    "the app, go to OAuth & Permissions, add it under Bot Token Scopes, click "
                    "Reinstall to Workspace, then paste the new Bot User OAuth Token here."
                )
            raise ManufacturingApiError(
                fix or f"Slack API request failed (HTTP category {status})", status=status
            )
        return payload, headers


@SourceRegistry.register
class SlackSource(CollaborationSource):
    connector_type = "slack"
    STREAM_NAME = "messages"
    SCOPE_FIELDS = ["workspace_id", "channel_ids"]

    def __init__(self, credentials: dict, config: dict):
        super().__init__(credentials, config)
        self.channels = identifiers(config, "channel_ids", r"[CG][A-Z0-9]+")
        self.workspace = required_text(config, "workspace_id")
        if not re.fullmatch(r"T[A-Z0-9]+", self.workspace):
            raise ValueError("workspace_id must be a Slack workspace ID (T…)")
        token = required_text(credentials, "access_token")
        if not token.startswith(("xoxp-", "xoxb-")):
            raise ValueError(
                "Paste the Bot User OAuth Token from your Slack app's OAuth & Permissions "
                "page. It starts with xoxb-."
            )
        self.token = token
        self.api = SlackApi(
            "https://slack.com/api", {"Authorization": "Bearer " + token}, subtree=True
        )
        self.stream_names = [self.STREAM_NAME]
        # Channel names Slack gave this run, and why it gave none for the rest.
        self._names: dict[str, str] = {}
        self._unnamed: dict[str, str] = {}

    def channel_label(self, channel: str) -> str:
        """How people know the channel: "#general (C123)", or the ID with no name."""
        name = self._names.get(channel)
        return f"#{name} ({channel})" if name else channel

    def _note_name(self, channel: str, payload: object) -> None:
        info = payload.get("channel") if isinstance(payload, dict) else None
        name = info.get("name") if isinstance(info, dict) else None
        # Slack names are at most 80 printable characters. Anything else is not
        # shown or stored, so a name can never forge log lines or bloat rows.
        if isinstance(name, str) and 0 < len(name) <= 80 and name.isprintable():
            self._names[channel] = name
        else:
            self._unnamed[channel] = "Slack returned no name for it."

    def _note_unnamed(self, channel: str, exc: ManufacturingApiError) -> None:
        # A name lookup is never a refusal of the channel: the read decides that.
        if isinstance(exc, SlackChannelRefused):
            self._unnamed[channel] = _HIDDEN_CHANNEL
        else:
            self._unnamed[channel] = f"Slack did not give its name. {exc}"

    def _name_url(self, channel: str) -> str:
        return self.url("conversations.info", channel=channel)

    async def name_channels(self) -> None:
        """Look up every channel's name once per sync. Never fails the sync.

        One conversations.info call per channel, before any history is read.
        """
        for channel in self.channels:
            try:
                self._note_name(channel, await self.get(self._name_url(channel)))
            except ManufacturingApiError as exc:
                self._note_unnamed(channel, exc)

    def _warn_unnamed(self) -> None:
        """One warning per reason, naming the channels Lodge read but shows by ID."""
        by_reason: dict[str, list[str]] = {}
        for channel, reason in self._unnamed.items():
            if channel not in self.skipped_items:
                by_reason.setdefault(reason, []).append(channel)
        for reason, channels in by_reason.items():
            noun = "channel" if len(channels) == 1 else "channels"
            self.sync_warnings.append(
                {
                    "code": CHANNEL_NAMES_UNAVAILABLE,
                    "message": f"Lodge shows Slack {noun} {', '.join(channels)} by ID. {reason}",
                }
            )

    def keys(self, name: str) -> list[str]:
        return ["_lodge_channel_id", "ts"]

    def source_path(self, name: str) -> str:
        return self.api.endpoint + "/conversations.history"

    def url(self, method: str, **params) -> str:
        return self.api.endpoint + "/" + method + "?" + urlencode(params)

    def check_access(self) -> None:
        identity, headers = self.api.get_with_headers(self.api.endpoint + "/auth.test")
        self.check_workspace(identity)
        granted = {scope.strip() for scope in str(headers.get("x-oauth-scopes") or "").split(",")}
        problem = missing_scope_message(self.token, granted, self.channels)
        if problem:
            raise ManufacturingApiError(problem, status=HTTPStatus.FORBIDDEN)
        for channel in self.channels:
            try:
                self.api.get(self.url("conversations.history", channel=channel, limit=1))
            except SlackChannelRefused as exc:
                # Only a refused channel needs its name, to say which one it is.
                try:
                    self._note_name(channel, self.api.get(self._name_url(channel)))
                except ManufacturingApiError:
                    # Named by ID; the refusal below is what the test reports.
                    pass
                raise SlackChannelsUnreadable(
                    f"Slack channel {self.channel_label(channel)}: {exc}"
                ) from exc

    def check_workspace(self, payload: dict) -> None:
        if payload.get("team_id") != self.workspace:
            raise ManufacturingApiError(
                f"This token belongs to Slack workspace {payload.get('team_id')}, not "
                f"{self.workspace}. Check the Workspace ID, or paste a token from the "
                "app installed in that workspace."
            )

    async def messages(self, method: str, channel: str, **params):
        seen: set[str] = set()
        for _ in range(100_000):
            payload = await self.get(self.url(method, channel=channel, limit=15, **params))
            for row in object_rows(payload, "messages"):
                ts = row.get("ts")
                if not isinstance(ts, str) or not re.fullmatch(r"[0-9]+\.[0-9]+", ts):
                    raise ManufacturingApiError("Slack returned an invalid message timestamp")
                yield row
            metadata = payload.get("response_metadata", {})
            if not isinstance(metadata, dict):
                raise ManufacturingApiError("Slack returned invalid pagination metadata")
            cursor = metadata.get("next_cursor")
            if not cursor:
                if payload.get("has_more") is True:
                    raise ManufacturingApiError("Slack omitted its continuation cursor")
                return
            params["cursor"] = continuation(cursor, seen)
        raise ManufacturingApiError("Slack exceeded the page limit; sync is incomplete")

    async def records(self, name: str):
        self.check_workspace(await self.get(self.api.endpoint + "/auth.test"))
        await self.name_channels()
        for channel in self.channels:
            try:
                async for row in self._channel_records(channel):
                    yield row
            except SlackChannelRefused as exc:
                self.skipped_items.add(
                    "Slack channel", channel, str(exc), label=self.channel_label(channel)
                )
        self._warn_unnamed()
        self.skipped_items.fail_if_all_skipped(self.channels, SlackChannelsUnreadable)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        """Being in no channel yet is not a broken sign-in.

        The login still works, so forms and messages keep working, and the sync
        is tried again: it succeeds on its own once someone invites Lodge.
        """
        if isinstance(exc, (SlackChannelRefused, SlackChannelsUnreadable)):
            return ConnectorError.from_kind(ConnectorErrorKind.UNKNOWN, message=str(exc))
        return CollaborationSource.categorize_error(exc)

    async def _channel_records(self, channel: str):
        """Every message and thread reply in one channel, with the channel's name
        when Slack gave one (None otherwise, never a guess)."""
        context = {"_lodge_channel_id": channel, "_lodge_channel_name": self._names.get(channel)}
        seen: set[str] = set()
        async for message in self.messages("conversations.history", channel):
            if message["ts"] not in seen:
                seen.add(message["ts"])
                yield with_context(message, **context)
            count = message.get("reply_count", 0)
            if type(count) is not int or count < 0:
                raise ManufacturingApiError("Slack returned an invalid reply count")
            if count:
                async for reply in self.messages(
                    "conversations.replies", channel, ts=message["ts"]
                ):
                    if reply["ts"] not in seen:
                        seen.add(reply["ts"])
                        yield with_context(reply, **context)

    @classmethod
    def spec(cls):
        return collaboration_spec(
            cls.connector_type,
            "Slack",
            "https://docs.slack.dev/reference/methods/conversations.replies/",
            {
                "workspace_id": {
                    "type": "string",
                    "title": "Workspace ID",
                    "description": (
                        "Starts with T, such as T01ABC2DEF. Open Slack in a browser: it is "
                        "the part after /client/ in app.slack.com/client/T01ABC2DEF/..."
                    ),
                },
                "channel_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Channel IDs",
                    "description": (
                        "Channels to read. Press Enter after each one. Most start with C, "
                        "such as C04XYZ123, private channels included. Only private channels "
                        "made before 2021 may start with G. In Slack, click the "
                        "channel name. The Channel ID is at the bottom. Invite the app to "
                        "each channel."
                    ),
                },
            },
            ["workspace_id", "channel_ids"],
            credentials={
                "type": "object",
                "required": ["access_token"],
                "properties": {
                    "access_token": {
                        "type": "string",
                        "format": "password",
                        SECRET_MARKER: True,
                        "title": "Access token",
                        "description": (
                            "The Bot User OAuth Token from your Slack app's OAuth & "
                            "Permissions page, starting with xoxb-. A user token (xoxp-) "
                            "can read channels but cannot send messages."
                        ),
                    }
                },
            },
            setup_guide=SetupGuide(
                console_url="https://api.slack.com/apps",
                console_label="Open Slack apps",
                steps=[
                    "Select Create an app, then Blank app. Name it (for example Lodge) "
                    "and pick your workspace.",
                    "In the left menu select OAuth & Permissions. Under Bot Token Scopes, "
                    "select Add an OAuth Scope and add each of these: chat:write, im:write, "
                    "mpim:write, users:read, users:read.email, channels:history, "
                    "groups:history, channels:read, groups:read. The last two let Lodge "
                    "show channel names.",
                    "At the top of the same page select Install to Workspace, then Allow.",
                    "Copy the Bot User OAuth Token (it starts with xoxb-) into Access token.",
                    "Open Slack in a browser. Copy the part of the address after /client/ "
                    "(it starts with T, such as T01ABC2DEF) into Workspace ID.",
                    "For each channel Lodge should read or post in, open it and type "
                    "/invite @Lodge (use your app's name). Then select the channel name and "
                    "copy the Channel ID at the bottom (such as C04XYZ123) into Channel IDs, "
                    "pressing Enter after each one.",
                    "Select Test connection. If a permission is missing, Lodge names it. Add "
                    "it in step 2, select Reinstall to Workspace, and paste the new token.",
                ],
            ),
            oauth=True,
        )
