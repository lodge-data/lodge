"""WhatsApp Business: approved templates and phone numbers as tables, and signed
incoming messages and delivery updates as events.

The Cloud API has no message-history endpoint, so conversations reach Lodge
only through webhooks from the moment the connection's callback is set up.
"""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import urlencode

from backend.core.connectors.providers.whatsapp.client import (
    GRAPH_API,
    WhatsAppAccount,
    WhatsAppError,
    account,
    graph_request,
    verify_token,
)
from backend.core.connectors.sources.manufacturing_api import (
    ManufacturingApiError,
    ManufacturingTableSource,
    ReadOnlyApi,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec, SetupGuide
from backend.core.connectors.webhooks.urls import connector_callback_url

INCOMING = "incoming_messages"
EVENTS_PATH = "whatsapp/events"
_TEMPLATE_FIELDS = "id,name,status,category,language,components,quality_score"


@SourceRegistry.register
class WhatsAppSource(ManufacturingTableSource):
    connector_type = "whatsapp"
    # Meta pushes every incoming message and delivery update, and STOP replies
    # must always land, so there is no per-connection switch to forget.
    ALWAYS_RECEIVES_WEBHOOKS = True
    stream_names = ["message_templates", "phone_numbers"]

    def __init__(self, credentials: dict, config: dict):
        self.account: WhatsAppAccount = account(credentials, config)
        self.api = ReadOnlyApi(
            GRAPH_API, {"Authorization": f"Bearer {self.account.access_token}"}, subtree=True
        )
        super().__init__(credentials, config)

    @staticmethod
    def validate_connection(credentials: dict, config: dict) -> None:
        account(credentials, config)

    def validate_webhook_credentials(self, credentials: dict) -> None:
        # Meta signs deliveries with the app secret, which account() required.
        return None

    def keys(self, name: str) -> list[str]:
        return ["id"]

    def source_path(self, name: str) -> str:
        return f"whatsapp:{name}"

    def _url(self, path: str, **params: str) -> str:
        return f"{GRAPH_API}/{path}" + (f"?{urlencode(params)}" if params else "")

    def _phone_numbers(self) -> list[dict[str, Any]]:
        payload = self.api.get(self._url(f"{self.account.business_account_id}/phone_numbers"))
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            raise ManufacturingApiError("Meta returned a malformed phone number list")
        return data

    def check_connection(self) -> tuple[bool, str | None]:
        try:
            numbers = self._phone_numbers()
        except ManufacturingApiError as exc:
            return False, str(exc)
        if not any(
            isinstance(n, dict) and str(n.get("id")) == self.account.phone_number_id
            for n in numbers
        ):
            return False, (
                f"Phone number ID {self.account.phone_number_id} is not in WhatsApp Business "
                f"Account {self.account.business_account_id}. Copy both from the same account."
            )
        return True, None

    async def records(self, name: str):
        waba = self.account.business_account_id
        if name == "phone_numbers":
            url: str | None = self._url(f"{waba}/phone_numbers")
        else:
            url = self._url(f"{waba}/message_templates", fields=_TEMPLATE_FIELDS, limit="100")
        for _ in range(10_000):
            if url is None:
                return
            payload = await asyncio.to_thread(self.api.get, url)
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
                raise ManufacturingApiError(f"Meta returned a malformed {name} page")
            for row in data:
                yield row
            paging = payload.get("paging")
            following = paging.get("next") if isinstance(paging, dict) else None
            url = following if isinstance(following, str) and following else None
        raise ManufacturingApiError(
            f"Meta exceeded the {name} page limit, so the sync is incomplete"
        )

    def _effective_callback(self) -> str | None:
        """Where Meta sends this number's messages now."""
        phone = graph_request(
            "GET",
            self.account.phone_number_id,
            self.account.access_token,
            params={"fields": "webhook_configuration"},
        )
        config = phone.get("webhook_configuration")
        config = config if isinstance(config, dict) else {}
        # Meta applies the most specific URL: the number, then the account, then the app.
        return (
            config.get("phone_number")
            or config.get("whatsapp_business_account")
            or config.get("application")
        )

    def _account_subscribed(self) -> bool:
        """Whether any app is subscribed to the account; Meta delivers nothing otherwise."""
        apps = graph_request(
            "GET", f"{self.account.business_account_id}/subscribed_apps", self.account.access_token
        )
        return bool(apps.get("data"))

    def connection_setup(self, connector: Any) -> list[dict[str, Any]]:
        url = connector_callback_url(connector.id, EVENTS_PATH)
        item: dict[str, Any] = {
            "key": INCOMING,
            "label": "Receive messages, delivery updates, and STOP requests",
            "value": url,
            "instructions": (
                "Lets Lodge read incoming WhatsApp messages and delivery updates, and stop "
                "messaging anyone who replies STOP. Select Set it up for me, and Lodge points "
                f"this phone number's webhook at Lodge. To do it by hand instead, open your "
                "Meta app, then WhatsApp, then Configuration. Paste this URL into Callback "
                f"URL, enter {verify_token(self.account.app_secret, connector.id)} as the "
                "Verify token, select Verify and save, and subscribe the messages field."
            ),
            "can_apply": url is not None,
        }
        if url is None:
            return [
                {
                    **item,
                    "status": "unavailable",
                    "instructions": (
                        "Incoming messages need Lodge on a public HTTPS address. This Lodge "
                        "is not, so messages and STOP requests cannot reach it yet."
                    ),
                }
            ]
        try:
            done = self._effective_callback() == url and self._account_subscribed()
        except WhatsAppError as exc:
            return [{**item, "status": "todo", "problem": str(exc)}]
        return [{**item, "status": "done" if done else "todo"}]

    def apply_connection_setup(self, connector: Any, key: str, value: str | None = None) -> None:
        if key != INCOMING or value is not None:
            raise ValueError("Unknown setup step.")
        url = connector_callback_url(connector.id, EVENTS_PATH)
        if url is None:
            raise ValueError("Incoming messages need Lodge on a public HTTPS address.")
        token = self.account.access_token
        try:
            if not self._account_subscribed():
                # Meta delivers nothing for an account no app is subscribed to. An
                # unsubscribed account has no account-level URL for this call to clear.
                graph_request("POST", f"{self.account.business_account_id}/subscribed_apps", token)
            graph_request(
                "POST",
                self.account.phone_number_id,
                token,
                body={
                    "webhook_configuration": {
                        "override_callback_uri": url,
                        "verify_token": verify_token(self.account.app_secret, connector.id),
                    }
                },
            )
        except WhatsAppError as exc:
            raise ValueError(str(exc)) from exc

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> list[str]:
        return list(cls.stream_names)

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="WhatsApp Business",
            documentation_url="https://developers.facebook.com/docs/whatsapp/cloud-api",
            config_schema={
                "type": "object",
                "properties": {
                    "phone_number_id": {
                        "type": "string",
                        "title": "Phone number ID",
                        "description": (
                            "In your Meta app, open WhatsApp, then API Setup. It is the "
                            "Phone number ID under the number you send from."
                        ),
                    },
                    "business_account_id": {
                        "type": "string",
                        "title": "WhatsApp Business Account ID",
                        "description": "On the same API Setup page, under the phone number.",
                    },
                },
                "required": ["phone_number_id", "business_account_id"],
            },
            credentials_schema={
                "type": "object",
                "properties": {
                    "access_token": {
                        "type": "string",
                        "title": "Access token",
                        "description": (
                            "A System User access token with whatsapp_business_messaging "
                            "and whatsapp_business_management, from Business settings, "
                            "then System users."
                        ),
                        SECRET_MARKER: True,
                    },
                    "app_secret": {
                        "type": "string",
                        "title": "App secret",
                        "description": (
                            "In your Meta app, open App settings, then Basic, and select "
                            "Show next to App secret. Lodge uses it to check that incoming "
                            "messages really come from Meta."
                        ),
                        SECRET_MARKER: True,
                    },
                },
                "required": ["access_token", "app_secret"],
            },
            setup_guide=SetupGuide(
                console_url="https://developers.facebook.com/apps/",
                console_label="Open your Meta apps",
                steps=[
                    "Open your Meta apps and choose the app that has WhatsApp added. Open "
                    "WhatsApp, then API Setup.",
                    "Copy the Phone number ID of the number you send from into Phone number "
                    "ID, and the WhatsApp Business Account ID into WhatsApp Business Account "
                    "ID. Select Continue.",
                    "In Meta Business settings, open System users, add a system user (or "
                    "choose one), assign it your app and your WhatsApp account, and generate a "
                    "token with whatsapp_business_messaging and whatsapp_business_management. "
                    "Paste it into Access token.",
                    "Back in the app, open App settings, then Basic. Select Show next to App "
                    "secret and copy it into App secret.",
                    "Choose who can use the connection and tick the messages Lodge may send. "
                    "Then connect. Lodge offers to set up incoming messages and STOP requests "
                    "for you in one click.",
                ],
            ),
        )


__all__ = ["WhatsAppSource"]
