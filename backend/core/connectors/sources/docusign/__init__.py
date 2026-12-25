"""DocuSign envelopes, recipients, and signed documents as Lodge tables and files."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.core.connectors.providers.connection_access import (
    ConnectionUnavailable,
    store_credential,
)
from backend.core.connectors.providers.docusign.client import DocuSignClient, DocuSignError
from backend.core.connectors.providers.docusign.connect import (
    HMAC_KEY_RE,
    HMAC_KEYS_CREDENTIAL,
    event_envelope_id,
    hmac_keys,
)
from backend.core.connectors.providers.signed_documents import flat_row
from backend.core.connectors.sources.base import Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.esignature import ESignatureSource
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec, SetupGuide
from backend.core.connectors.webhooks.verifiers import public_webhook_url

DEFAULT_START_DATE = "2000-01-01"
# Status changes recorded while a sync runs, or with clock skew, are reread.
CURSOR_OVERLAP = timedelta(minutes=10)


LISTENER = "connect_listener"
CONNECT_KEY = "connect_key"
MANUAL_LISTENER = (
    "In DocuSign, open Admin, then Integrations, then Connect, then Add Configuration, then "
    "Custom. "
    "Name it Lodge, paste this address into URL to Publish, set Data Format to JSON "
    "(SIM), turn on Include HMAC Signature, tick every Envelope and Recipient event, "
    "and select Save."
)


CHECK_FIXES = {
    401: "DocuSign signed this connection out. Select Reconnect and sign in to DocuSign again.",
    403: "This DocuSign user cannot read envelopes through the API. Ask your DocuSign "
    "administrator to give the user permission to send envelopes, then test again.",
}


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@SourceRegistry.register
class DocuSignSource(ESignatureSource):
    connector_type = "docusign"
    PROVIDER = "DocuSign"
    ERROR = DocuSignError
    TABLES = {
        "envelopes": ("envelopes", ["envelopeId"]),
        "recipients": ("recipients", ["envelopeId", "recipientId"]),
    }

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        start = config.get("start_date", DEFAULT_START_DATE)
        if not isinstance(start, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", start):
            raise ValueError("Start date must be a date such as 2024-01-31.")
        self.start_date = f"{start}T00:00:00Z"

    def make_client(self, session_factory: Any, connector: Any) -> DocuSignClient:
        return DocuSignClient(
            session_factory=session_factory,
            connector_id=connector.id,
            project_id=connector.project_id,
            tenant_id=connector.tenant_id,
            actor_id=self.actor_id,
            background=self.background,
        )

    def check_connection(self) -> tuple[bool, str | None]:
        try:
            self.runtime().status_changes(_iso(datetime.now(timezone.utc) - timedelta(days=1)), 0)
        except DocuSignError as exc:
            return False, exc.explained(CHECK_FIXES)
        return True, None

    def listing_streams(self) -> list[Stream]:
        return [EnvelopeStream(self)]

    def connection_setup(self, connector: Any) -> list[dict[str, Any]]:
        url = public_webhook_url(connector.id)
        listener: dict[str, Any] = {
            "key": LISTENER,
            "label": "Send envelope updates to Lodge",
            "value": url,
            "can_apply": url is not None,
            "instructions": "Lets Lodge update an envelope the moment someone views, signs, "
            "or declines it. Select Set it up for me (you must be a DocuSign administrator), "
            "or do it by hand: " + MANUAL_LISTENER,
        }
        if url is None:
            listener.update(
                status="unavailable",
                instructions="DocuSign can only send updates to Lodge on a public HTTPS "
                "address. This Lodge is not one, so envelopes update on each sync instead.",
            )
        else:
            try:
                listener["status"] = "done" if url in self.runtime().connect_listeners() else "todo"
            except DocuSignError as exc:
                listener.update(status="todo", problem=str(exc))
        key = {
            "key": CONNECT_KEY,
            "label": "Paste your DocuSign Connect key",
            "value": None,
            "can_apply": False,
            "input": {"secret": True, "placeholder": "44 characters ending in ="},
            "status": "done" if hmac_keys(self.credentials.get(HMAC_KEYS_CREDENTIAL)) else "todo",
            "instructions": "Proves each update really comes from DocuSign. In DocuSign, open "
            "Admin, then Integrations, then Connect, then Connect Keys, select Add Secret Key, "
            "and copy the "
            "key it shows (44 letters, numbers, and symbols ending in =). Paste it here. "
            "DocuSign shows each key only once.",
        }
        return [listener, key]

    def apply_connection_setup(self, connector: Any, key: str, value: str | None = None) -> None:
        if key == LISTENER:
            url = public_webhook_url(connector.id)
            if url is None:
                raise ValueError("DocuSign cannot reach this Lodge; it is not on public HTTPS.")
            client = self.runtime()
            try:
                if url not in client.connect_listeners():
                    client.create_connect_listener(url)
            except DocuSignError as exc:
                if exc.status_code in (401, 403):
                    raise ValueError(
                        "Only a DocuSign administrator can turn on updates. Ask one to "
                        "select Set it up for me, or follow the steps by hand."
                    ) from exc
                raise
            return
        if key != CONNECT_KEY:
            raise ValueError("Unknown setup step.")
        pasted = (value or "").strip()
        if not HMAC_KEY_RE.fullmatch(pasted):
            raise ValueError(
                "That is not a DocuSign Connect key. A key is 44 characters and ends with =. "
                "In DocuSign, open Admin, then Integrations, then Connect, then Connect Keys, "
                "and copy it again."
            )
        keys = hmac_keys(self.credentials.get(HMAC_KEYS_CREDENTIAL))
        try:
            store_credential(
                self._session_factory,
                connector,
                actor_id=self.actor_id,
                name=HMAC_KEYS_CREDENTIAL,
                value=" ".join(dict.fromkeys([*keys, pasted])),
            )
        except ConnectionUnavailable as exc:
            raise ValueError(str(exc)) from exc

    def completed_id(self, request: dict[str, Any]) -> str | None:
        return str(request["envelopeId"]) if request.get("status") == "completed" else None

    def document_title(self, request: dict[str, Any]) -> str:
        return str(request.get("emailSubject") or request["envelopeId"])

    def download(self, request_id: str) -> bytes:
        return self.client.combined_document(request_id)

    def fetch_request(self, request_id: str) -> dict[str, Any]:
        return self.client.envelope(request_id)

    def request_rows(self, request: dict[str, Any], document_id: str | None) -> None:
        envelope_id = str(request["envelopeId"])
        self.rows.setdefault("envelopes", []).append(
            flat_row(request, signed_document_file_id=document_id)
        )
        recipients = request.get("recipients")
        for kind, people in recipients.items() if isinstance(recipients, dict) else ():
            for person in people if isinstance(people, list) else ():
                if isinstance(person, dict) and person.get("recipientId"):
                    self.rows.setdefault("recipients", []).append(
                        flat_row(person, envelopeId=envelope_id, recipientGroup=kind)
                    )

    def event_row(self, event: Any, payload: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
        envelope_id = event_envelope_id(payload)
        return (
            {
                "event_id": event.event_id,
                "event": payload.get("event"),
                "envelopeId": envelope_id,
                "generatedDateTime": payload.get("generatedDateTime"),
                "received_at": event.received_at.isoformat(),
                "source_payload": event.raw_body,
            },
            envelope_id,
        )

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="DocuSign",
            documentation_url="https://developers.docusign.com/docs/esign-rest-api/",
            supports_oauth=True,
            oauth_provider_key="docusign",
            config_schema={
                "type": "object",
                "properties": {
                    "start_date": {
                        "type": "string",
                        "format": "date",
                        "title": "Read envelopes changed since",
                        "default": DEFAULT_START_DATE,
                        "description": "The first sync reads every envelope changed since "
                        "this date; later syncs read only new changes.",
                    },
                    "download_documents": {
                        "type": "boolean",
                        "title": "Keep signed documents",
                        "default": True,
                        "description": "Save each completed envelope's signed PDF, with its "
                        "certificate of completion, as a project file.",
                    },
                    "webhook_enabled": {
                        "type": "boolean",
                        "title": "Receive DocuSign Connect events",
                        "default": False,
                        "description": "Update envelopes as soon as DocuSign reports a change.",
                    },
                },
            },
            features={
                "supports_incremental": True,
                "trigger_modes": ["scheduled", "manual", "webhook"],
            },
            setup_guide=SetupGuide(
                console_url="https://app.docusign.com/",
                console_label="Open DocuSign",
                steps=[
                    "You need a DocuSign user who can send envelopes. Use the Open DocuSign "
                    "link to confirm you can sign in.",
                    "Select Connect with DocuSign below and sign in on the DocuSign page. "
                    "Lodge connects your default DocuSign account, the one marked Default "
                    "when you select your profile picture. To use another account, make it "
                    "your default in DocuSign first.",
                    "Select Allow on DocuSign's permission page. Lodge asks only to read "
                    "and send envelopes.",
                    "Read envelopes changed since: leave 2000-01-01 to bring in everything, "
                    "or pick a recent date to start small. Leave Keep signed documents on "
                    "to save each finished PDF as a project file.",
                    "Choose who can use the connection. Tick the Envelope actions you want "
                    "Lodge to do, such as sending an envelope, and tick the option that "
                    "lets project pipelines use it unattended if you want live updates.",
                    "Select Receive DocuSign Connect events to see changes the moment "
                    "someone signs, then connect. Lodge shows a Finish setup window that "
                    "creates the Connect configuration for you (a DocuSign administrator "
                    "selects Set it up for me) and asks you to paste a Connect key. To "
                    "get one, in DocuSign open Admin, then Integrations, then Connect, then "
                    "Connect Keys, "
                    "select Add Secret Key, and copy the key it shows. It is 44 letters, "
                    "numbers, and symbols ending in =, like 3f9Kq...2Zc=. DocuSign shows "
                    "a key only once.",
                ],
            ),
        )


class EnvelopeStream(Stream):
    """Envelopes whose status changed since the last sync, with their recipients."""

    name = "envelopes"
    primary_key = "envelopeId"
    state_mode = "internal"
    emit_documents = False

    def __init__(self, source: DocuSignSource) -> None:
        self.source = source
        self.next_from_date: str | None = None

    async def read_records(self, sync_mode: SyncMode, stream_state: dict | None = None):
        source = self.source
        client = source.runtime()
        from_date = (stream_state or {}).get("from_date") or source.start_date
        self.next_from_date = _iso(datetime.now(timezone.utc) - CURSOR_OVERLAP)
        position = 0
        while True:
            source.check_cancelled()
            page = await asyncio.to_thread(client.status_changes, from_date, position)
            envelopes = page["envelopes"]
            for row in await asyncio.to_thread(source.absorb, envelopes):
                yield StreamRecord(data=row)
            end = int(page.get("endPosition") or position + len(envelopes) - 1)
            total = int(page.get("totalSetSize") or 0)
            if not envelopes or end + 1 >= total:
                return
            position = end + 1

    def get_updated_state(self, current_stream_state, latest_record_data):
        return {"from_date": self.next_from_date or (current_stream_state or {}).get("from_date")}
