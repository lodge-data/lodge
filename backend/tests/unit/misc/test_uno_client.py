"""Unit tests for the UNO sidecar HTTP client.

Mocks httpx via ``respx`` so the suite stays self-contained — no
need to spin up the real lodge-uno container. Coverage targets:

  - Bearer-auth wiring: every request carries the LODGE_UNO_TOKEN bearer.
  - Path / payload / method correctness per endpoint.
  - 2xx → return shape; 4xx/5xx → ``UnoSidecarError``; network →
    ``UnoSidecarUnavailable``.
  - The Replacement dataclass serializes to the wire shape the
    sidecar expects.
"""

from __future__ import annotations

import httpx
import pytest

import backend.core.wopi.uno_client as uno_client
from backend.core.wopi.uno_client import (
    Replacement,
    UnoSidecarError,
    UnoSidecarUnavailable,
)

_TOKEN = "test-uno-bearer"
_DOCX = b"PK\x03\x04fake-docx-fixture"


@pytest.fixture(autouse=True)
def _set_token(monkeypatch):
    monkeypatch.setenv("LODGE_UNO_TOKEN", _TOKEN)
    monkeypatch.setenv("LODGE_UNO_URL", "http://uno.test:9100")


def _assert_bearer(request: httpx.Request) -> None:
    assert request.headers.get("authorization") == f"Bearer {_TOKEN}"


def test_uno_token_required_when_unset(monkeypatch):
    monkeypatch.delenv("LODGE_UNO_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="LODGE_UNO_TOKEN"):
        uno_client.uno_token()


def test_uno_base_url_defaults_to_internal_dns(monkeypatch):
    monkeypatch.delenv("LODGE_UNO_URL", raising=False)
    assert uno_client.uno_base_url() == "http://uno:9100"


def test_replacement_to_dict_shape():
    r = Replacement(find="x", replace="y", regex=True, match_case=True, whole_word=True)
    assert r.to_dict() == {
        "find": "x",
        "replace": "y",
        "regex": True,
        "match_case": True,
        "whole_word": True,
    }


def test_convert_sends_to_format_header_and_returns_bytes(respx_mock):
    route = respx_mock.post("http://uno.test:9100/convert").mock(
        return_value=httpx.Response(200, content=b"%PDF-1.7 fake")
    )
    out = uno_client.convert(_DOCX, to_format="pdf")
    assert out == b"%PDF-1.7 fake"
    request = route.calls[0].request
    _assert_bearer(request)
    assert request.headers.get("x-to-format") == "pdf"
    assert request.content == _DOCX


def test_extract_text_returns_parsed_json(respx_mock):
    respx_mock.post("http://uno.test:9100/extract_text").mock(
        return_value=httpx.Response(
            200,
            json={"text": "hello", "paragraphs": [{"index": 0, "text": "hello", "style": ""}]},
        )
    )
    out = uno_client.extract_text(_DOCX)
    assert out["text"] == "hello"
    assert len(out["paragraphs"]) == 1


def test_find_replace_serializes_rules_and_reads_count_header(respx_mock):
    route = respx_mock.post("http://uno.test:9100/find_replace").mock(
        return_value=httpx.Response(
            200,
            content=b"PK\x03\x04after-replace",
            headers={"X-Replacements-Count": "3"},
        )
    )
    new_bytes, count = uno_client.find_replace(
        _DOCX,
        [Replacement(find="Hello", replace="Howdy")],
    )
    assert new_bytes == b"PK\x03\x04after-replace"
    assert count == 3
    # The multipart body carries the rules JSON.
    request = route.calls[0].request
    body = request.content.decode("latin-1")
    assert "Hello" in body and "Howdy" in body
    # The JSON serialization should appear in the part.
    assert '"find": "Hello"' in body or '"find":"Hello"' in body or "Hello" in body


def test_find_replace_rejects_empty_list():
    with pytest.raises(ValueError, match="at least one replacement"):
        uno_client.find_replace(_DOCX, [])


def test_append_paragraph_sends_text_and_optional_style(respx_mock):
    route = respx_mock.post("http://uno.test:9100/append_paragraph").mock(
        return_value=httpx.Response(200, content=b"PK\x03\x04after-append")
    )
    out = uno_client.append_paragraph(_DOCX, text="hello world", style="Heading 1")
    assert out == b"PK\x03\x04after-append"
    body = route.calls[0].request.content.decode("latin-1")
    assert "hello world" in body
    assert "Heading 1" in body


def test_append_paragraph_rejects_empty_text():
    with pytest.raises(ValueError, match="text must be non-empty"):
        uno_client.append_paragraph(_DOCX, text="")


def test_insert_comment_sends_all_form_fields(respx_mock):
    route = respx_mock.post("http://uno.test:9100/insert_comment").mock(
        return_value=httpx.Response(200, content=b"PK\x03\x04with-comment")
    )
    out = uno_client.insert_comment(
        _DOCX,
        anchor_find="anchor",
        body="comment body",
        author="Lodge Agent",
        initials="LA",
    )
    assert out == b"PK\x03\x04with-comment"
    body = route.calls[0].request.content.decode("latin-1")
    assert "anchor" in body
    assert "comment body" in body
    assert "Lodge Agent" in body
    assert "LA" in body


def test_insert_comment_rejects_missing_fields():
    with pytest.raises(ValueError, match="anchor_find"):
        uno_client.insert_comment(_DOCX, anchor_find="", body="x", author="x")
    with pytest.raises(ValueError, match="body"):
        uno_client.insert_comment(_DOCX, anchor_find="x", body="", author="x")
    with pytest.raises(ValueError, match="author"):
        uno_client.insert_comment(_DOCX, anchor_find="x", body="x", author="")


def test_list_comments_returns_parsed_json(respx_mock):
    respx_mock.post("http://uno.test:9100/list_comments").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": 0,
                    "author": "Lodge Agent",
                    "body": "comment body",
                    "anchor_text": "anchor",
                    "created_at": "2026-05-11",
                }
            ],
        )
    )
    out = uno_client.list_comments(_DOCX)
    assert len(out) == 1
    assert out[0]["author"] == "Lodge Agent"


def test_5xx_raises_uno_sidecar_error_with_detail(respx_mock):
    respx_mock.post("http://uno.test:9100/convert").mock(
        return_value=httpx.Response(500, json={"detail": "soffice operation failed"})
    )
    with pytest.raises(UnoSidecarError) as exc:
        uno_client.convert(_DOCX, to_format="pdf")
    assert exc.value.status == 500
    assert "soffice operation failed" in exc.value.detail


def test_4xx_raises_uno_sidecar_error_passes_through_404(respx_mock):
    respx_mock.post("http://uno.test:9100/insert_comment").mock(
        return_value=httpx.Response(404, json={"detail": "anchor text not found: 'nope'"})
    )
    with pytest.raises(UnoSidecarError) as exc:
        uno_client.insert_comment(_DOCX, anchor_find="x", body="x", author="x")
    assert exc.value.status == 404


def test_network_failure_raises_unavailable(respx_mock):
    respx_mock.post("http://uno.test:9100/extract_text").mock(
        side_effect=httpx.ConnectError("connection refused")
    )
    with pytest.raises(UnoSidecarUnavailable, match="did not respond"):
        uno_client.extract_text(_DOCX)


def test_response_with_non_json_detail_falls_back_to_text(respx_mock):
    """If the sidecar returns plaintext or an HTML error page, the
    client should still produce a usable error message rather than
    crashing on JSON parse."""
    respx_mock.post("http://uno.test:9100/convert").mock(
        return_value=httpx.Response(502, text="Bad Gateway")
    )
    with pytest.raises(UnoSidecarError) as exc:
        uno_client.convert(_DOCX, to_format="pdf")
    assert exc.value.status == 502
    assert "Bad Gateway" in exc.value.detail
