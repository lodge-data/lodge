"""Prove the complete shipped edge forwards parts before the client finishes."""

import hashlib
import http.client
import json
import ssl
import threading

PART = b"x" * (64 * 1024)
COUNT = 128
PATH = (
    "/api/projects/00000000-0000-4000-8000-000000000001/files/upload/sessions/"
    "00000000-0000-4000-8000-000000000002/chunks/0"
)


def receive_upload(handler, started: threading.Event) -> None:
    remaining = int(handler.headers.get("Content-Length", "0"))
    chunked = handler.headers.get("Transfer-Encoding", "").lower() == "chunked"
    digest = hashlib.sha256()
    size = 0
    while chunked or remaining:
        if chunked:
            length = int(handler.rfile.readline().split(b";", 1)[0], 16)
            if length == 0:
                handler.rfile.readline()
                break
        else:
            length = min(remaining, len(PART))
        part = handler.rfile.read(length)
        if not part:
            break
        digest.update(part)
        size += len(part)
        remaining -= len(part)
        started.set()
        if chunked:
            handler.rfile.read(2)
    body = json.dumps({"bytes": size, "sha256": digest.hexdigest()}).encode()
    forwarded = [
        name
        for name in (
            "Cookie",
            "Authorization",
            "Referer",
            "X-Tenant-Id",
            "X-Lodge-Branch-Id",
        )
        if handler.headers.get(name)
    ]
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("X-Stub-Forwarded", ",".join(forwarded) or "none")
    handler.send_header("X-Stub-Forwarded-For", handler.headers.get("X-Forwarded-For", ""))
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def check_upload_streaming(checks, host: str, port: int, started: threading.Event) -> None:
    for chunked in (False, True):
        started.clear()
        conn = http.client.HTTPSConnection(
            "127.0.0.1", port, context=ssl._create_unverified_context(), timeout=10
        )
        try:
            conn.putrequest("PUT", PATH, skip_host=True)
            conn.putheader("Host", host)
            conn.putheader("Authorization", "Bearer upload-stream-probe")
            conn.putheader("Content-Type", "application/octet-stream")
            conn.putheader(
                "Transfer-Encoding" if chunked else "Content-Length",
                "chunked" if chunked else str(len(PART) * COUNT),
            )
            conn.endheaders()
            encoded = f"{len(PART):x}\r\n".encode() + PART + b"\r\n" if chunked else PART
            conn.send(encoded)
            streamed = started.wait(2)
            for _ in range(COUNT - 1):
                conn.send(encoded)
            if chunked:
                conn.send(b"0\r\n\r\n")
            response = conn.getresponse()
            body = json.loads(response.read())
            digest = hashlib.sha256()
            for _ in range(COUNT):
                digest.update(PART)
            checks.check(
                streamed
                and response.status == 200
                and body == {"bytes": len(PART) * COUNT, "sha256": digest.hexdigest()},
                f"{'chunked' if chunked else 'known-length'} 8 MiB upload "
                "reaches API before completion",
                f"early={streamed} status={response.status} body={body}",
            )
        finally:
            conn.close()
