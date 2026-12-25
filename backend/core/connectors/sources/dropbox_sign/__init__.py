"""Dropbox Sign signature requests, signers, and signed documents as tables and files."""

from __future__ import annotations

import asyncio
from typing import Any

from backend.core.connectors.oauth.providers import PROVIDER_SIGN_IN_CREDENTIAL_KEY
from backend.core.connectors.providers.dropbox_sign.callbacks import event_signature_request_id
from backend.core.connectors.providers.dropbox_sign.client import (
    DropboxSignClient,
    DropboxSignError,
)
from backend.core.connectors.providers.signed_documents import flat_row
from backend.core.connectors.sources.base import Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.esignature import ESignatureSource
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec, SetupGuide
from backend.core.connectors.webhooks.verifiers import public_webhook_url

CALLBACK = "account_callback"
CHECK_FIXES = {
    401: "Dropbox Sign did not accept this API key. In Dropbox Sign, open Settings, then "
    "API, select Generate key, and paste the new key.",
    403: "This Dropbox Sign plan does not include live API requests. Ask the account owner "
    "to upgrade to a paid API plan, or tick Send test requests.",
}


@SourceRegistry.register
class DropboxSignSource(ESignatureSource):
    connector_type = "dropbox_sign"
    PROVIDER = "Dropbox Sign"
    ERROR = DropboxSignError
    RESTARTS_FROM_BEGINNING = True
    TABLES = {
        "signature_requests": ("signature requests", ["signature_request_id"]),
        "signatures": ("signers", ["signature_id"]),
    }

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self.include_team = config.get("include_team_requests", False)
        test_mode = config.get("test_mode", False)
        if not isinstance(self.include_team, bool) or not isinstance(test_mode, bool):
            raise ValueError("Team and test mode settings must be true or false.")
        if config.get("webhook_enabled") and credentials.get(PROVIDER_SIGN_IN_CREDENTIAL_KEY):
            # Dropbox Sign signs each event with the account's API key, which a
            # sign-in never gives Lodge, so events could not be verified.
            raise ValueError(
                "Live Dropbox Sign events need an API key connection. A Dropbox Sign "
                "sign-in updates on its sync schedule instead."
            )

    def make_client(self, session_factory: Any, connector: Any) -> DropboxSignClient:
        return DropboxSignClient(
            session_factory=session_factory,
            connector_id=connector.id,
            project_id=connector.project_id,
            tenant_id=connector.tenant_id,
            actor_id=self.actor_id,
            background=self.background,
        )

    def check_connection(self) -> tuple[bool, str | None]:
        try:
            self.runtime().account_id()
        except DropboxSignError as exc:
            return False, exc.explained(CHECK_FIXES)
        return True, None

    def listing_streams(self) -> list[Stream]:
        return [SignatureRequestStream(self)]

    def connection_setup(self, connector: Any) -> list[dict[str, Any]]:
        url = public_webhook_url(connector.id)
        item: dict[str, Any] = {
            "key": CALLBACK,
            "label": "Send request updates to Lodge",
            "value": url,
            "can_apply": url is not None,
            "instructions": "Lets Lodge update a request the moment someone views, signs, "
            "or declines it. Select Set it up for me, or do it by hand: in Dropbox Sign, "
            "open Settings, then API, paste this address into Account callback, and select "
            "Test, then Save.",
        }
        if url is None:
            return [
                {
                    **item,
                    "status": "unavailable",
                    "instructions": "Dropbox Sign can only send updates to Lodge on a public "
                    "HTTPS address. This Lodge is not one, so requests update on each sync.",
                }
            ]
        try:
            current = self.runtime().account().get("callback_url")
        except DropboxSignError as exc:
            return [{**item, "status": "todo", "problem": str(exc)}]
        return [{**item, "status": "done" if current == url else "todo"}]

    def apply_connection_setup(self, connector: Any, key: str, value: str | None = None) -> None:
        if key != CALLBACK:
            raise ValueError("Unknown setup step.")
        url = public_webhook_url(connector.id)
        if url is None:
            raise ValueError("Dropbox Sign cannot reach this Lodge; it is not on public HTTPS.")
        self.runtime().set_callback_url(url)

    def completed_id(self, request: dict[str, Any]) -> str | None:
        return str(request["signature_request_id"]) if request.get("is_complete") else None

    def document_title(self, request: dict[str, Any]) -> str:
        return str(request.get("title") or request["signature_request_id"])

    def download(self, request_id: str) -> bytes:
        return self.client.signed_pdf(request_id)

    def fetch_request(self, request_id: str) -> dict[str, Any]:
        return self.client.signature_request(request_id)

    def request_rows(self, request: dict[str, Any], document_id: str | None) -> None:
        request_id = str(request["signature_request_id"])
        self.rows.setdefault("signature_requests", []).append(
            flat_row(request, signed_document_file_id=document_id)
        )
        for signer in request.get("signatures") or ():
            if isinstance(signer, dict) and signer.get("signature_id"):
                self.rows.setdefault("signatures", []).append(
                    flat_row(signer, signature_request_id=request_id)
                )

    def event_row(self, event: Any, payload: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
        event_details = payload.get("event")
        details = event_details if isinstance(event_details, dict) else {}
        request_id = event_signature_request_id(payload)
        return (
            {
                "event_id": event.event_id,
                "event_type": details.get("event_type"),
                "event_time": details.get("event_time"),
                "signature_request_id": request_id,
                "received_at": event.received_at.isoformat(),
                "source_payload": event.raw_body,
            },
            request_id,
        )

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            supports_oauth=True,
            api_key_alternative=True,
            connector_type=cls.connector_type,
            display_name="Dropbox Sign",
            documentation_url="https://developers.hellosign.com/api/reference/",
            config_schema={
                "type": "object",
                "properties": {
                    "include_team_requests": {
                        "type": "boolean",
                        "title": "Include the whole team's requests",
                        "default": False,
                        "description": "Read requests sent by every member of the team, "
                        "not only this account.",
                    },
                    "download_documents": {
                        "type": "boolean",
                        "title": "Keep signed documents",
                        "default": True,
                        "description": "Save each completed request's signed PDF as a "
                        "project file.",
                    },
                    "test_mode": {
                        "type": "boolean",
                        "title": "Send test requests",
                        "default": False,
                        "description": "Requests Lodge sends are non-binding test requests. "
                        "Test requests work on any Dropbox Sign account.",
                    },
                    "webhook_enabled": {
                        "type": "boolean",
                        "title": "Receive Dropbox Sign events",
                        "default": False,
                        "description": "Update requests as soon as Dropbox Sign reports a "
                        "change. Needs an API key connection: Dropbox Sign signs its events "
                        "with that key.",
                    },
                },
            },
            credentials_schema={
                "type": "object",
                "required": ["api_key"],
                "properties": {
                    "api_key": {
                        "type": "string",
                        "format": "password",
                        "title": "API key",
                        "pattern": "^\\s*[0-9a-fA-F]{64}\\s*$",
                        "description": "In Dropbox Sign, open Settings, then API, and select "
                        "Generate key. It is 64 letters and numbers, like 3f2c...9a1b. Lodge "
                        "also uses it to confirm updates really come from Dropbox Sign.",
                        SECRET_MARKER: True,
                    },
                },
            },
            features={
                "supports_incremental": False,
                "trigger_modes": ["scheduled", "manual", "webhook"],
            },
            setup_guide=SetupGuide(
                console_url="https://app.hellosign.com/home/myAccount?current_tab=integrations#api",
                console_label="Open Dropbox Sign API settings",
                steps=[
                    "Sign in to Dropbox Sign with the account whose requests you want in "
                    "Lodge. Live signature requests need a paid API plan. Test requests "
                    "work on any account.",
                    "Open Settings, then API (the Open Dropbox Sign API settings link goes "
                    "straight there).",
                    "Select Generate key. The key is 64 letters and numbers, like "
                    "3f2c8a91d4e7b605...e1a9 (a long string with no spaces).",
                    "Copy the key into API key below. Lodge stores it encrypted and never "
                    "shows it again.",
                    "Tick Include the whole team's requests only if you want requests sent "
                    "by teammates too. Tick Send test requests to try Lodge without a paid "
                    "API plan. Test requests are not legally binding.",
                    "Choose who can use the connection and tick the Signature request "
                    "actions you want Lodge to do, such as sending a request for signature.",
                    "Select Receive Dropbox Sign events to see changes the moment someone "
                    "signs, then connect. Lodge then offers a Finish setup window where "
                    "Set it up for me puts Lodge's address in your account callback. "
                    "Dropbox Sign has one account callback, so this replaces any callback "
                    "address already there.",
                ],
            ),
        )


class SignatureRequestStream(Stream):
    """Every signature request, newest first, with its signers."""

    name = "signature_requests"
    primary_key = "signature_request_id"
    state_mode = "internal"
    emit_documents = False

    def __init__(self, source: DropboxSignSource) -> None:
        self.source = source

    async def read_records(self, sync_mode: SyncMode, stream_state: dict | None = None):
        source = self.source
        client = source.runtime()
        page = 1
        while True:
            source.check_cancelled()
            data = await asyncio.to_thread(client.list_page, page, include_team=source.include_team)
            for row in await asyncio.to_thread(source.absorb, data["signature_requests"]):
                yield StreamRecord(data=row)
            info = data.get("list_info") if isinstance(data.get("list_info"), dict) else {}
            if page >= int(info.get("num_pages") or 0):
                return
            page += 1
