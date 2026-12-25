from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from backend.core.ingestion.codex_pdf_requests import extract_page
from backend.core.ingestion.codex_pdf_response import CodexResponseError, parse_strict_response


@pytest.mark.parametrize(
    ("field", "required", "payload"),
    [
        (
            "transcription",
            {"transcription", "blocks", "uncertainties", "needs_review"},
            {
                "transcription": " \n ",
                "blocks": [],
                "uncertainties": [],
                "needs_review": True,
            },
        ),
        (
            "corrected_transcription",
            {"corrected_transcription", "issues", "needs_review"},
            {
                "corrected_transcription": "",
                "issues": ["No text returned."],
                "needs_review": True,
            },
        ),
    ],
)
def test_strict_response_rejects_blank_transcriptions(
    field: str,
    required: set[str],
    payload: dict,
) -> None:
    with pytest.raises(CodexResponseError, match=rf"{field} must not be blank"):
        parse_strict_response(json.dumps(payload), required=required)


class _Completions:
    def __init__(self, *, transport_failure: bool = False, always_blank: bool = False) -> None:
        self.calls = 0
        self.transport_failure = transport_failure
        self.always_blank = always_blank

    async def create(self, **kwargs):
        del kwargs
        self.calls += 1
        if self.transport_failure and self.calls == 1:
            raise httpx.RemoteProtocolError("incomplete chunked read")
        blank = self.always_blank or self.calls == 1
        transcription = " \n " if blank else "Recovered visible text"
        content = json.dumps(
            {
                "transcription": transcription,
                "blocks": [],
                "uncertainties": [],
                "needs_review": False,
            }
        )
        return SimpleNamespace(
            id=f"response-{self.calls}",
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        )


@pytest.mark.asyncio
async def test_extract_page_retries_blank_transcription_once() -> None:
    completions = _Completions()
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))

    parsed, raw, response_id = await extract_page(
        client=client,
        model="gpt-5.6-luna",
        filename="scan.pdf",
        page_number=47,
        page_count=100,
        image_bytes=b"page-image",
        detail="original",
        check_cancelled=lambda: None,
    )

    assert parsed["transcription"] == "Recovered visible text"
    assert json.loads(raw)["transcription"] == "Recovered visible text"
    assert response_id == "response-2"
    assert completions.calls == 2


@pytest.mark.asyncio
async def test_a_page_still_blank_after_the_retry_is_kept_for_review() -> None:
    completions = _Completions(always_blank=True)
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))

    parsed, _raw, _response_id = await extract_page(
        client=client,
        model="gpt-5.6-luna",
        filename="scan.pdf",
        page_number=12,
        page_count=100,
        image_bytes=b"page-image",
        detail="original",
        check_cancelled=lambda: None,
    )

    assert completions.calls == 2
    assert parsed["transcription"].strip() == ""
    assert parsed["needs_review"] is True
    assert any("blank" in note for note in parsed["uncertainties"])


@pytest.mark.asyncio
async def test_extract_page_retries_transient_transport_failure(monkeypatch) -> None:
    completions = _Completions(transport_failure=True)
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr("backend.core.ingestion.codex_pdf_requests.asyncio.sleep", fake_sleep)

    parsed, _raw, response_id = await extract_page(
        client=client,
        model="gpt-5.6-luna",
        filename="scan.pdf",
        page_number=55,
        page_count=265,
        image_bytes=b"page-image",
        detail="original",
        check_cancelled=lambda: None,
    )

    assert parsed["transcription"] == "Recovered visible text"
    assert response_id == "response-2"
    assert completions.calls == 2
    assert sleeps == [1.0]
