"""End-to-end smoke test for the lodge-uno sidecar.

Builds a minimal valid docx in-memory using stdlib zipfile, then walks
every endpoint and asserts the response shape. Run after
``docker compose up uno -d`` against the running container.

Exit code 0 = all endpoints behaved. Non-zero = first failure logged.
This is not a pytest — keeping it dependency-free so it runs anywhere
``curl`` and the stdlib are available.
"""

from __future__ import annotations

import json
import os
import secrets
import sys
import urllib.error
import urllib.request
import zipfile
from io import BytesIO

UNO_URL = os.environ.get("UNO_URL", "http://127.0.0.1:9100")
UNO_TOKEN = os.environ.get("LODGE_UNO_TOKEN", "localdev-uno-token")


def _build_minimal_docx(body_text: str = "Hello world from Lodge smoke test.") -> bytes:
    """Build a tiny but valid docx (Word 2007 OOXML) entirely from
    stdlib zipfile. soffice round-trips it cleanly because the XML is
    the canonical layout."""
    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""  # noqa: E501
    rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""  # noqa: E501
    word_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"></Relationships>"""
    document = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p>
      <w:r>
        <w:t xml:space="preserve">{body_text}</w:t>
      </w:r>
    </w:p>
  </w:body>
</w:document>"""
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/_rels/document.xml.rels", word_rels)
        zf.writestr("word/document.xml", document)
    return buf.getvalue()


def _request(
    path: str,
    *,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    with_auth: bool = True,
) -> tuple[int, dict[str, str], bytes]:
    h = dict(headers or {})
    if with_auth:
        h["Authorization"] = f"Bearer {UNO_TOKEN}"
    req = urllib.request.Request(UNO_URL + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read() or b""


def _multipart(parts: dict[str, tuple[str | None, bytes, str]]) -> tuple[bytes, str]:
    """Hand-built multipart/form-data body for the stdlib-only smoke test.
    parts: name -> (filename_or_None, payload, content_type). Returns
    (body, content_type_header). Uses CRLF as RFC 7578 mandates — the
    stdlib's email module emits LF in some paths which FastAPI rejects."""
    boundary = "----LodgeUnoSmoke" + secrets.token_hex(12)
    buf = BytesIO()
    for name, (filename, payload, ctype) in parts.items():
        buf.write(f"--{boundary}\r\n".encode())
        if filename is None:
            buf.write(f'Content-Disposition: form-data; name="{name}"\r\n'.encode())
        else:
            disp = f'Content-Disposition: form-data; name="{name}"; filename="{filename}"'
            buf.write(disp.encode() + b"\r\n")
        buf.write(f"Content-Type: {ctype}\r\n\r\n".encode())
        buf.write(payload)
        buf.write(b"\r\n")
    buf.write(f"--{boundary}--\r\n".encode())
    return buf.getvalue(), f"multipart/form-data; boundary={boundary}"


def _passed(name: str) -> None:
    print(f"  PASS  {name}")


def _failed(name: str, detail: str) -> None:
    print(f"  FAIL  {name}: {detail}")
    sys.exit(1)


def test_health_ok() -> None:
    status, _, body = _request("/health", with_auth=False)
    if status != 200:
        _failed("health", f"expected 200, got {status}: {body!r}")
    payload = json.loads(body)
    if payload.get("status") != "ok":
        _failed("health", f"expected status=ok, got {payload}")
    _passed("health -> 200 ok, soffice connected")


def test_auth_required() -> None:
    status, _, _ = _request(
        "/extract_text",
        method="POST",
        data=b"x",
        with_auth=False,
    )
    if status != 401:
        _failed("auth_required", f"expected 401 without bearer, got {status}")
    _passed("missing bearer -> 401")


def test_auth_wrong_token() -> None:
    status, _, _ = _request(
        "/extract_text",
        method="POST",
        data=b"x",
        headers={"Authorization": "Bearer wrong-token"},
        with_auth=False,
    )
    if status != 401:
        _failed("auth_wrong_token", f"expected 401 with bad token, got {status}")
    _passed("wrong bearer -> 401")


def test_extract_text(docx: bytes) -> None:
    status, _, body = _request(
        "/extract_text",
        method="POST",
        data=docx,
        headers={"Content-Type": "application/octet-stream"},
    )
    if status != 200:
        _failed("extract_text", f"status={status} body={body[:200]!r}")
    payload = json.loads(body)
    if "Hello world" not in payload.get("text", ""):
        _failed("extract_text", f"expected 'Hello world' in text, got {payload}")
    if not isinstance(payload.get("paragraphs"), list) or len(payload["paragraphs"]) < 1:
        _failed("extract_text", f"expected non-empty paragraphs list, got {payload}")
    _passed(f"extract_text -> {len(payload['paragraphs'])} paragraph(s), text matches")


def test_convert(docx: bytes) -> None:
    status, headers, body = _request(
        "/convert",
        method="POST",
        data=docx,
        headers={"Content-Type": "application/octet-stream", "X-To-Format": "txt"},
    )
    if status != 200:
        _failed("convert(txt)", f"status={status} body={body[:200]!r}")
    if b"Hello world" not in body:
        _failed("convert(txt)", f"output missing 'Hello world': {body[:200]!r}")
    _passed("convert -> txt body contains source text")

    status, headers, body = _request(
        "/convert",
        method="POST",
        data=docx,
        headers={"Content-Type": "application/octet-stream", "X-To-Format": "pdf"},
    )
    if status != 200:
        _failed("convert(pdf)", f"status={status} body={body[:200]!r}")
    if not body.startswith(b"%PDF"):
        _failed("convert(pdf)", f"output not a PDF: {body[:8]!r}")
    _passed("convert -> pdf has %PDF header")


def test_convert_bad_format(docx: bytes) -> None:
    status, _, _ = _request(
        "/convert",
        method="POST",
        data=docx,
        headers={"Content-Type": "application/octet-stream", "X-To-Format": "wat"},
    )
    if status != 400:
        _failed("convert(bad)", f"expected 400 for bogus format, got {status}")
    _passed("convert with bad format -> 400")


def test_find_replace(docx: bytes) -> None:
    body_payload, ctype = _multipart(
        {
            "file": ("input.docx", docx, "application/octet-stream"),
            "replacements": (
                None,
                json.dumps([{"find": "Hello", "replace": "Howdy"}]).encode(),
                "text/plain",
            ),
        }
    )
    status, headers, body = _request(
        "/find_replace",
        method="POST",
        data=body_payload,
        headers={"Content-Type": ctype},
    )
    if status != 200:
        _failed("find_replace", f"status={status} body={body[:200]!r}")
    count = headers.get("X-Replacements-Count") or headers.get("x-replacements-count")
    if count != "1":
        _failed("find_replace", f"expected X-Replacements-Count=1, got {count}")
    # Round-trip: convert the result to txt and verify replacement landed.
    status, _, txt = _request(
        "/convert",
        method="POST",
        data=body,
        headers={"Content-Type": "application/octet-stream", "X-To-Format": "txt"},
    )
    if status != 200 or b"Howdy" not in txt or b"Hello" in txt:
        _failed("find_replace.roundtrip", f"replacement did not land: {txt[:200]!r}")
    _passed("find_replace -> 1 replacement, round-trip confirms 'Howdy'")


def test_append_paragraph(docx: bytes) -> None:
    body_payload, ctype = _multipart(
        {
            "file": ("input.docx", docx, "application/octet-stream"),
            "text": (None, b"This was appended by the agent.", "text/plain"),
        }
    )
    status, _, body = _request(
        "/append_paragraph",
        method="POST",
        data=body_payload,
        headers={"Content-Type": ctype},
    )
    if status != 200:
        _failed("append_paragraph", f"status={status} body={body[:200]!r}")
    status, _, txt = _request(
        "/convert",
        method="POST",
        data=body,
        headers={"Content-Type": "application/octet-stream", "X-To-Format": "txt"},
    )
    if status != 200 or b"appended by the agent" not in txt:
        _failed("append_paragraph.roundtrip", f"appended text missing: {txt[:200]!r}")
    _passed("append_paragraph -> round-trip confirms new paragraph")


def test_insert_and_list_comment(docx: bytes) -> None:
    body_payload, ctype = _multipart(
        {
            "file": ("input.docx", docx, "application/octet-stream"),
            "anchor_find": (None, b"Hello", "text/plain"),
            "body": (None, b"This is an agent comment.", "text/plain"),
            "author": (None, b"Lodge Agent", "text/plain"),
        }
    )
    status, _, body = _request(
        "/insert_comment",
        method="POST",
        data=body_payload,
        headers={"Content-Type": ctype},
    )
    if status != 200:
        _failed("insert_comment", f"status={status} body={body[:200]!r}")
    status, _, listed = _request(
        "/list_comments",
        method="POST",
        data=body,
        headers={"Content-Type": "application/octet-stream"},
    )
    if status != 200:
        _failed("list_comments", f"status={status} body={listed[:200]!r}")
    comments = json.loads(listed)
    if not comments or comments[0].get("body") != "This is an agent comment.":
        _failed("list_comments", f"expected one comment with body, got {comments}")
    if comments[0].get("author") != "Lodge Agent":
        _failed("list_comments", f"expected author=Lodge Agent, got {comments[0]}")
    _passed("insert_comment + list_comments -> 1 annotation visible")


def test_insert_comment_missing_anchor(docx: bytes) -> None:
    body_payload, ctype = _multipart(
        {
            "file": ("input.docx", docx, "application/octet-stream"),
            "anchor_find": (None, b"nonexistent-anchor-zzz", "text/plain"),
            "body": (None, b"x", "text/plain"),
            "author": (None, b"agent", "text/plain"),
        }
    )
    status, _, _ = _request(
        "/insert_comment",
        method="POST",
        data=body_payload,
        headers={"Content-Type": ctype},
    )
    if status != 404:
        _failed("insert_comment.missing_anchor", f"expected 404, got {status}")
    _passed("insert_comment missing anchor -> 404")


def main() -> None:
    docx = _build_minimal_docx()
    print(f"Testing UNO sidecar at {UNO_URL}")
    print(f"Built minimal fixture: {len(docx)} bytes")
    test_health_ok()
    test_auth_required()
    test_auth_wrong_token()
    test_extract_text(docx)
    test_convert(docx)
    test_convert_bad_format(docx)
    test_find_replace(docx)
    test_append_paragraph(docx)
    test_insert_and_list_comment(docx)
    test_insert_comment_missing_anchor(docx)
    print("\nAll endpoints OK.")


if __name__ == "__main__":
    main()
