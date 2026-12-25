"""Read Quo workspace records into governed, keyed Lodge tables."""

from __future__ import annotations

import asyncio
import re
import time
from urllib.parse import quote, urlencode

from backend.core.connectors.sources.collaboration_api import (
    CollaborationSource,
    collaboration_spec,
    continuation,
    object_rows,
    required_text,
)
from backend.core.connectors.sources.manufacturing_api import ManufacturingApiError, ReadOnlyApi
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, SetupGuide

_ENDPOINT = "https://api.quo.com/v1"
_E164 = re.compile(r"\+[1-9]\d{1,14}\Z")
_STREAMS = ("contacts", "phone_numbers", "users", "conversations", "messages", "calls", "tasks")


@SourceRegistry.register
class QuoSource(CollaborationSource):
    connector_type = "quo"
    STREAM_NAME = "conversations"

    def __init__(self, credentials: dict, config: dict):
        super().__init__(credentials, config)
        self.api = ReadOnlyApi(
            _ENDPOINT, {"Authorization": required_text(credentials, "api_key")}, subtree=True
        )
        include_details = config.get("include_call_details", False)
        if not isinstance(include_details, bool):
            raise ValueError("include_call_details must be true or false")
        self.include_call_details = include_details
        self.stream_names = list(_STREAMS)
        self._last_request = 0.0

    @classmethod
    def predict_table_names(cls, config: dict) -> list[str]:
        return [f"Quo {name}" for name in _STREAMS]

    def keys(self, name: str) -> list[str]:
        return ["taskId" if name == "tasks" else "id"]

    def source_path(self, name: str) -> str:
        return f"quo:{name}"

    def check_access(self) -> None:
        payload = self.api.get(f"{_ENDPOINT}/phone-numbers")
        if not isinstance(payload, dict):
            raise ManufacturingApiError("Quo returned an invalid phone numbers response")
        object_rows(payload, "data")

    async def get(self, url: str) -> dict:
        self.api.check_cancelled()
        wait = 0.11 - (time.monotonic() - self._last_request)
        if wait > 0:
            await asyncio.sleep(wait)
        self._last_request = time.monotonic()
        return await super().get(url)

    async def pages(self, path: str, *, page_size: int = 100, **params):
        seen: set[str] = set()
        total_read = 0
        for _ in range(100_000):
            url = f"{_ENDPOINT}/{path}?" + urlencode(
                {"maxResults": page_size, **params}, doseq=True
            )
            payload = await self.get(url)
            rows = object_rows(payload, "data")
            total_read += len(rows)
            for row in rows:
                yield row
            # Quo's task schema omits nextPageToken on the final page.
            if "nextPageToken" not in payload and path != "tasks":
                raise ManufacturingApiError("Quo response omitted pagination metadata")
            token = payload.get("nextPageToken")
            if token is None or token == "":
                if path == "tasks" and (
                    not isinstance(payload.get("totalItems"), int)
                    or isinstance(payload["totalItems"], bool)
                    or payload["totalItems"] > total_read
                ):
                    raise ManufacturingApiError("Quo task pagination is incomplete")
                return
            params["pageToken"] = continuation(token, seen)
        raise ManufacturingApiError("Quo exceeded the page limit; sync is incomplete")

    async def records(self, name: str):
        if name == "phone_numbers":
            payload = await self.get(f"{_ENDPOINT}/phone-numbers")
            for row in object_rows(payload, "data"):
                yield row
            return
        if name not in {"messages", "calls"}:
            async for row in self.pages(
                name, page_size=50 if name in {"contacts", "users"} else 100
            ):
                yield row
            return

        unsupported = 0
        seen: set[str] = set()
        async for conversation in self.pages("conversations"):
            number = conversation.get("phoneNumberId")
            participants = conversation.get("participants")
            if (
                not isinstance(number, str)
                or not number
                or not isinstance(participants, list)
                or not participants
                or len(participants) > (1 if name == "calls" else 10)
                or any(not isinstance(p, str) or not _E164.fullmatch(p) for p in participants)
            ):
                unsupported += 1
                continue
            async for row in self.pages(name, phoneNumberId=number, participants=participants):
                record_id = row.get("id")
                if not isinstance(record_id, str) or not record_id:
                    raise ManufacturingApiError(f"Quo returned a {name} record without an ID")
                if record_id in seen:
                    continue
                seen.add(record_id)
                if name == "calls" and self.include_call_details:
                    row = await self._call_details(row, record_id)
                yield row
        if unsupported:
            self.sync_warnings.append(
                {
                    "code": f"quo_{name}_unsupported_conversations",
                    "message": (
                        f"Quo's {name} API cannot retrieve {unsupported} conversation(s) with "
                        "unsupported participants. Conversation records were still imported."
                    ),
                }
            )

    async def _call_details(self, row: dict, record_id: str) -> dict:
        if "_lodge_transcript" in row or "_lodge_summary" in row:
            raise ManufacturingApiError("Quo call fields collide with connector details")
        details = {}
        for key, path in (
            ("_lodge_transcript", "call-transcripts"),
            ("_lodge_summary", "call-summaries"),
        ):
            payload = await self.get(f"{_ENDPOINT}/{path}/{quote(record_id, safe='')}")
            if not isinstance(payload.get("data"), dict):
                raise ManufacturingApiError(f"Quo returned an invalid {path} response")
            if payload["data"].get("callId") != record_id:
                raise ManufacturingApiError(f"Quo returned {path} for a different call")
            details[key] = payload["data"]
        return {**row, **details}

    @classmethod
    def spec(cls):
        return collaboration_spec(
            cls.connector_type,
            "Quo",
            "https://www.quo.com/docs/api-reference/introduction",
            {
                "include_call_details": {
                    "type": "boolean",
                    "title": "Include call transcripts and summaries",
                    "default": False,
                    "description": (
                        "Read transcripts and summaries for each call. "
                        "Requires a Quo Business or Scale plan."
                    ),
                }
            },
            [],
            credentials={
                "type": "object",
                "required": ["api_key"],
                "properties": {
                    "api_key": {
                        "type": "string",
                        "format": "password",
                        SECRET_MARKER: True,
                        "title": "API key",
                        "description": (
                            "Generate in Quo workspace settings under API. "
                            "Quo API keys grant full workspace access."
                        ),
                    }
                },
            },
            setup_guide=SetupGuide(
                console_url="https://my.quo.com/",
                console_label="Open Quo",
                steps=[
                    "Sign in to Quo as a workspace owner or admin and open "
                    "workspace settings, then API.",
                    "Generate an API key for Lodge and copy it into API key.",
                    "Select whether to include call transcripts and summaries, "
                    "then review access and connect.",
                ],
            ),
        )
