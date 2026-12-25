"""Twilio message history and signed delivery/reply events as Lodge tables."""

from __future__ import annotations

import asyncio
import base64
from typing import Any, Callable
from urllib.parse import urlencode

from backend.core.connectors.providers.twilio.client import (
    API_ORIGIN,
    SERVICE_SID_RE,
    TwilioClient,
    TwilioError,
)
from backend.core.connectors.providers.twilio.senders import (
    LODGE_SMS,
    TwilioSender,
    connection_sender,
    validate_own_account,
)
from backend.core.connectors.sources.manufacturing_api import (
    ManufacturingApiError,
    ManufacturingTableSource,
    ReadOnlyApi,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec, SetupGuide
from backend.core.connectors.webhooks.urls import connector_callback_url

REPLIES = "incoming_messages"
INBOUND_PATH = "twilio/inbound"


@SourceRegistry.register
class TwilioSource(ManufacturingTableSource):
    connector_type = "twilio"
    # Twilio calls back on every delivery update and reply; there is no
    # per-connection switch to forget, and STOP replies must always land.
    ALWAYS_RECEIVES_WEBHOOKS = True
    stream_names = ["messages"]

    def __init__(self, credentials: dict, config: dict):
        self.validate_connection(credentials, config)
        self._credentials = credentials
        self._cancel: Callable[[], bool] | None = None
        self.sender: TwilioSender | None = None
        super().__init__(credentials, config)

    @staticmethod
    def validate_connection(credentials: dict, config: dict) -> None:
        validate_own_account(credentials, config)

    def validate_webhook_credentials(self, credentials: dict) -> None:
        # Twilio signs callbacks with the sending account's auth token, which
        # validate_connection already required (or the Lodge subaccount holds).
        return None

    def bind_runtime(self, *, session_factory: Any, connector: Any) -> None:
        super().bind_runtime(session_factory=session_factory, connector=connector)
        with session_factory() as session:
            try:
                self.sender = connection_sender(session, connector, self._credentials)
            except ValueError as exc:
                raise ManufacturingApiError(str(exc), status=403) from exc
        account = self.sender.account
        token = base64.b64encode(f"{account.account_sid}:{account.auth_token}".encode()).decode()
        self.api = ReadOnlyApi(
            f"{API_ORIGIN}/2010-04-01/Accounts/{account.account_sid}",
            {"Authorization": "Basic " + token},
            subtree=True,
        )
        self.api.cancel = self._cancel

    def set_cancel_checker(self, checker: Callable[[], bool] | None) -> None:
        self._cancel = checker
        if hasattr(self, "api"):
            self.api.cancel = checker

    def _require_runtime(self) -> TwilioSender:
        if self.sender is None:
            raise ManufacturingApiError("Twilio connection runtime is unavailable.")
        return self.sender

    def keys(self, name: str) -> list[str]:
        return ["sid"]

    def source_path(self, name: str) -> str:
        return "twilio:messages"

    def check_connection(self) -> tuple[bool, str | None]:
        try:
            self._require_runtime()
            self.api.get(self.api.endpoint + "/Messages.json?PageSize=1")
        except ManufacturingApiError as exc:
            return False, str(exc)
        return True, None

    async def _pages(self, **filters: str):
        url: str | None = (
            self.api.endpoint + "/Messages.json?" + urlencode({"PageSize": 1000, **filters})
        )
        for _ in range(100_000):
            if url is None:
                return
            payload = await asyncio.to_thread(self.api.get, url)
            messages = payload.get("messages") if isinstance(payload, dict) else None
            if not isinstance(messages, list):
                raise ManufacturingApiError("Twilio returned a malformed message page")
            for message in messages:
                if not isinstance(message, dict):
                    raise ManufacturingApiError("Twilio returned a malformed message")
                yield message
            next_uri = payload.get("next_page_uri")
            url = f"{API_ORIGIN}{next_uri}" if next_uri else None
        raise ManufacturingApiError("Twilio exceeded the page limit; sync is incomplete")

    async def records(self, name: str):
        sender = self._require_runtime().sender
        if SERVICE_SID_RE.fullmatch(sender):
            # The list API cannot filter by messaging service; the account is
            # the connection's own (or the tenant's Lodge subaccount), and only
            # this sender's messages enter the table.
            async for message in self._pages():
                if message.get("messaging_service_sid") == sender:
                    yield message
            return
        seen: set[str] = set()
        for filters in ({"From": sender}, {"To": sender}):
            async for message in self._pages(**filters):
                if message.get("sid") not in seen:
                    seen.add(message["sid"])
                    yield message

    def _inbound(self) -> tuple[TwilioClient, str, str | None]:
        """The client, the sender, and where Twilio currently sends its replies."""
        sender = self._require_runtime()
        client = TwilioClient(sender.account)
        if SERVICE_SID_RE.fullmatch(sender.sender):
            current = client.messaging_service(sender.sender).get("inbound_request_url")
        else:
            current = client.phone_number(sender.sender).get("sms_url")
        return client, sender.sender, current

    def connection_setup(self, connector: Any) -> list[dict[str, Any]]:
        url = connector_callback_url(connector.id, INBOUND_PATH)
        sender = self._require_runtime().sender
        if SERVICE_SID_RE.fullmatch(sender):
            where = (
                "In the Twilio Console, open Messaging, then Services, then the service "
                f"{sender}. Open Integration, choose Send a webhook, paste this into "
                "Request URL, and select Save."
            )
        else:
            where = (
                "In the Twilio Console, open Phone Numbers, then Active numbers, then "
                f"{sender}. Under Messaging configuration, set A message comes in to "
                "Webhook, paste this URL, keep HTTP POST, and select Save."
            )
        managed = connector.connector_type == LODGE_SMS
        item = {
            "key": REPLIES,
            "label": "Receive replies and STOP requests",
            # Lodge texting runs on Lodge's subaccount, which the organization
            # cannot open, so it gets the button and nothing to paste.
            "value": None if managed else url,
            "instructions": (
                "Lets Lodge read replies and stop texting anyone who replies STOP. "
                + (
                    "Select Set it up for me."
                    if managed
                    else "Select Set it up for me, or do it by hand: " + where
                )
            ),
            "can_apply": url is not None,
        }
        if url is None:
            return [
                {
                    **item,
                    "status": "unavailable",
                    "instructions": (
                        "Replies need Lodge on a public HTTPS address. This Lodge is not, "
                        "so replies and STOP requests cannot reach it yet."
                    ),
                }
            ]
        try:
            _, _, current = self._inbound()
        except (TwilioError, ManufacturingApiError) as exc:
            problem = (
                "Lodge's texting account for your organization needs attention. Contact "
                "Lodge support; nothing on your side needs to change."
                if managed
                else str(exc)
            )
            return [{**item, "status": "todo", "problem": problem}]
        return [{**item, "status": "done" if current == url else "todo"}]

    def apply_connection_setup(self, connector: Any, key: str, value: str | None = None) -> None:
        if key != REPLIES or value is not None:
            raise ValueError("Unknown setup step.")
        url = connector_callback_url(connector.id, INBOUND_PATH)
        if url is None:
            raise ValueError("Replies need Lodge on a public HTTPS address.")
        try:
            client, sender, _ = self._inbound()
            if SERVICE_SID_RE.fullmatch(sender):
                client.set_service_inbound_url(sender, url)
            else:
                client.set_number_sms_url(client.phone_number(sender)["sid"], url)
        except (TwilioError, ManufacturingApiError) as exc:
            if connector.connector_type == LODGE_SMS:
                raise ValueError(
                    "Lodge could not finish this for your organization's texting number. "
                    "Contact Lodge support; nothing on your side needs to change."
                ) from exc
            raise ValueError(str(exc)) from exc

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> list[str]:
        return ["messages"]

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Twilio SMS",
            documentation_url="https://www.twilio.com/docs/messaging",
            config_schema={
                "type": "object",
                "properties": {
                    "sender": {
                        "type": "string",
                        "title": "Send from",
                        "description": (
                            "Your messaging service SID (starts with MG, from Messaging > "
                            "Services) or the Twilio number you text from, like +15551234567."
                        ),
                    },
                },
                "required": ["sender"],
            },
            credentials_schema={
                "type": "object",
                "properties": {
                    "account_sid": {
                        "type": "string",
                        "title": "Account SID",
                        "description": (
                            "On the Twilio Console home page under Account Info. It starts "
                            "with AC and is 34 characters long."
                        ),
                    },
                    "auth_token": {
                        "type": "string",
                        "title": "Auth token",
                        "description": "Under Account Info, select Show next to Auth Token.",
                        SECRET_MARKER: True,
                    },
                },
                "required": ["account_sid", "auth_token"],
            },
            setup_guide=SetupGuide(
                console_url="https://console.twilio.com/",
                console_label="Open the Twilio Console",
                steps=[
                    "Sign in to Twilio with the Open the Twilio Console link.",
                    "Open Messaging, then Services, and copy the SID of the service you text "
                    "from (it starts with MG) into Send from. If you text from one number "
                    "instead, enter that number, like +15551234567.",
                    "Select Continue. On the Console home page, under Account Info, copy the "
                    "Account SID (it starts with AC) into Account SID.",
                    "Next to Auth Token, select Show, and copy it into Auth token.",
                    "Choose who can use the connection and tick Send text messages so Lodge "
                    "can text. Then connect. Lodge offers to set up replies and STOP requests "
                    "for you in one click.",
                ],
            ),
        )


@SourceRegistry.register
class LodgeSmsSource(TwilioSource):
    """Texting Lodge pays for, from the organization's Lodge-managed number."""

    connector_type = LODGE_SMS

    @staticmethod
    def validate_connection(credentials: dict, config: dict) -> None:
        if any(credentials.get(key) for key in ("account_sid", "auth_token")) or config.get(
            "sender"
        ):
            raise ValueError(
                "Lodge texting uses the number Lodge set up for your organization; "
                "it takes no Twilio account details."
            )

    @classmethod
    def check_project_eligibility(cls, session: Any, project: Any) -> None:
        from backend.core.connectors.providers.twilio.senders import lodge_credential_status
        from backend.modules.metering.sms_funding import sms_funding_policy

        if (
            project.tenant_id is None
            or sms_funding_policy(session, project.tenant_id) is None
            or lodge_credential_status(session, project.tenant_id) is None
        ):
            raise ValueError(
                "Lodge texting is not turned on for your organization. Ask Lodge to turn "
                "it on, or connect your own Twilio account with Twilio SMS instead."
            )

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Lodge texting",
            documentation_url="https://www.twilio.com/docs/messaging",
            config_schema={"type": "object", "properties": {}},
            credentials_schema={"type": "object", "properties": {}},
            setup_guide=SetupGuide(
                steps=[
                    "There is nothing to copy. Lodge set up a texting number for your "
                    "organization and pays for the messages.",
                    "Name the connection and connect. Lodge then offers to set up replies and "
                    "STOP requests in one click.",
                ],
            ),
        )


__all__ = ["LodgeSmsSource", "TwilioSource"]
