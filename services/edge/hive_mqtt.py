"""Durable MQTT transport for Hive edge observers.

The outbox is deliberately not a world model. It stores opaque, already signed
messages until the broker confirms QoS 1 delivery; the ontology remains the
only interpreted and queryable source of truth.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import ssl
import stat
import threading
import time
from argparse import ArgumentParser, Namespace
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from edge.hive_message_auth import verify_payload

DEFAULT_DRAIN_BATCH_SIZE = 32


@dataclass(frozen=True)
class OutboxStats:
    pending_count: int
    oldest_age_seconds: float | None


def default_outbox_path(observer: str) -> Path:
    state_home = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    observer_key = hashlib.sha256(observer.encode()).hexdigest()[:16]
    return state_home / "lodge" / "hive" / f"{observer_key}.sqlite3"


def stable_client_id(prefix: str, identity: str) -> str:
    digest = hashlib.sha256(identity.encode()).hexdigest()[:20]
    return f"{prefix}-{digest}"


def add_security_arguments(parser: ArgumentParser) -> None:
    parser.add_argument("--mqtt-username")
    parser.add_argument("--mqtt-password-file", type=Path)
    parser.add_argument("--mqtt-ca-file", type=Path)
    parser.add_argument("--mqtt-cert-file", type=Path)
    parser.add_argument("--mqtt-key-file", type=Path)


def configure_security(client: Any, args: Namespace) -> None:
    cert_file = args.mqtt_cert_file
    key_file = args.mqtt_key_file
    if bool(cert_file) != bool(key_file):
        raise ValueError("--mqtt-cert-file and --mqtt-key-file must be provided together")
    if cert_file is not None and args.mqtt_ca_file is None:
        raise ValueError("--mqtt-ca-file is required with an MQTT client certificate")
    if args.mqtt_password_file is not None and not args.mqtt_username:
        raise ValueError("--mqtt-username is required with --mqtt-password-file")
    if args.mqtt_password_file is not None and args.mqtt_ca_file is None:
        raise ValueError("--mqtt-ca-file is required with MQTT password authentication")

    password = None
    if args.mqtt_password_file is not None:
        password = _read_private_text(args.mqtt_password_file, "MQTT password")
    if args.mqtt_username:
        client.username_pw_set(args.mqtt_username, password=password)
    if args.mqtt_ca_file is not None:
        _require_regular_file(args.mqtt_ca_file, "MQTT CA certificate")
        if cert_file is not None:
            _require_regular_file(cert_file, "MQTT client certificate")
        if key_file is not None:
            _require_private_file(key_file, "MQTT client key")
        try:
            client.tls_set(
                ca_certs=str(args.mqtt_ca_file),
                certfile=str(cert_file) if cert_file else None,
                keyfile=str(key_file) if key_file else None,
            )
        except (OSError, ssl.SSLError) as exc:
            raise ValueError(f"could not configure MQTT TLS: {exc}") from exc


def _read_private_text(path: Path, label: str) -> str:
    _require_private_file(path, label)
    try:
        value = path.read_text().strip()
    except OSError as exc:
        raise ValueError(f"could not read {label.lower()} {path}: {exc}") from exc
    if not value:
        raise ValueError(f"{label} file is empty")
    return value


def _require_private_file(path: Path, label: str) -> None:
    file_stat = _require_regular_file(path, label)
    if os.name == "posix" and file_stat.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ValueError(f"{label} file must not be accessible by group or others")


def _require_regular_file(path: Path, label: str) -> os.stat_result:
    try:
        file_stat = path.stat()
    except OSError as exc:
        raise ValueError(f"could not inspect {label.lower()} {path}: {exc}") from exc
    if not stat.S_ISREG(file_stat.st_mode):
        raise ValueError(f"{label} must be a regular file")
    return file_stat


class SqliteOutbox:
    """A write-through FIFO that deletes only broker-confirmed messages."""

    def __init__(self, path: Path) -> None:
        parent_existed = path.parent.exists()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == "posix" and not parent_existed:
            path.parent.chmod(0o700)
        self.path = path
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute(
            """
            CREATE TABLE IF NOT EXISTS mqtt_outbox (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id TEXT NOT NULL UNIQUE,
                topic TEXT NOT NULL,
                payload BLOB NOT NULL,
                created_at REAL NOT NULL,
                last_published_at REAL
            )
            """
        )
        self._db.commit()
        if os.name == "posix":
            path.chmod(0o600)

    def enqueue(self, message_id: str, topic: str, payload: str) -> int:
        with self._lock:
            cursor = self._db.execute(
                """
                INSERT INTO mqtt_outbox(message_id, topic, payload, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (message_id, topic, payload.encode(), time.time()),
            )
            self._db.commit()
            return int(cursor.lastrowid)

    def publish_pending(
        self,
        client: Any,
        *,
        ack_timeout_seconds: float = 10.0,
        retry_seconds: float = 5.0,
        max_messages: int = DEFAULT_DRAIN_BATCH_SIZE,
    ) -> int:
        """Publish due rows but retain them until an ontology commit receipt."""

        if max_messages <= 0:
            raise ValueError("max_messages must be positive")

        confirmed = 0
        while confirmed < max_messages and client.is_connected():
            now = time.time()
            with self._lock:
                row = self._db.execute(
                    """
                    SELECT id, topic, payload
                    FROM mqtt_outbox
                    WHERE last_published_at IS NULL OR last_published_at <= ?
                    ORDER BY id
                    LIMIT 1
                    """,
                    (now - retry_seconds,),
                ).fetchone()
            if row is None:
                break
            row_id, topic, payload = row
            try:
                info = client.publish(topic, payload, qos=1)
            except RuntimeError:
                break
            if info.rc != 0:
                break
            try:
                info.wait_for_publish(timeout=ack_timeout_seconds)
            except RuntimeError:
                break
            if not info.is_published():
                break
            with self._lock:
                self._db.execute(
                    "UPDATE mqtt_outbox SET last_published_at = ? WHERE id = ?",
                    (time.time(), row_id),
                )
                self._db.commit()
            confirmed += 1
        return confirmed

    def acknowledge(self, message_id: str) -> bool:
        with self._lock:
            cursor = self._db.execute("DELETE FROM mqtt_outbox WHERE message_id = ?", (message_id,))
            self._db.commit()
            return cursor.rowcount == 1

    def acknowledge_exact(self, message_id: str, content_hash: str) -> bool:
        """Delete one row only when a signed receipt names its exact bytes."""

        with self._lock:
            row = self._db.execute(
                "SELECT id, payload FROM mqtt_outbox WHERE message_id = ?",
                (message_id,),
            ).fetchone()
            if row is None or not isinstance(content_hash, str):
                return False
            row_id, payload = row
            if hashlib.sha256(bytes(payload)).hexdigest() != content_hash:
                return False
            cursor = self._db.execute("DELETE FROM mqtt_outbox WHERE id = ?", (row_id,))
            self._db.commit()
            return cursor.rowcount == 1

    def pending_count(self) -> int:
        return self.stats().pending_count

    def stats(self) -> OutboxStats:
        """Return one consistent snapshot of retained delivery work."""

        with self._lock:
            row = self._db.execute("SELECT count(*), min(created_at) FROM mqtt_outbox").fetchone()
        pending = int(row[0]) if row else 0
        oldest = None if not row or row[1] is None else max(0.0, time.time() - float(row[1]))
        return OutboxStats(pending_count=pending, oldest_age_seconds=oldest)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def __enter__(self) -> SqliteOutbox:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


def configure_commit_receipts(
    client: Any,
    *,
    observer: str,
    signing_key: bytes,
    outbox: SqliteOutbox,
) -> None:
    topic = f"hive/commit/{observer}/+"

    def on_connect(
        connected_client: Any, _userdata: Any, _flags: Any, reason: Any, _props: Any
    ) -> None:
        if not reason.is_failure:
            connected_client.subscribe(topic, qos=1)

    def on_message(_client: Any, _userdata: Any, message: Any) -> None:
        try:
            payload = json.loads(message.payload.decode())
        except (RecursionError, UnicodeDecodeError, ValueError):
            return
        if (
            isinstance(payload, dict)
            and payload.get("observer") == observer
            and payload.get("raw_envelope_retained") is True
            and payload.get("outcome") in {"normalized", "raw_retained_rejected"}
            and verify_payload(payload, signing_key)
        ):
            message_id = payload.get("message_id")
            content_hash = payload.get("content_hash")
            if isinstance(message_id, str) and isinstance(content_hash, str):
                outbox.acknowledge_exact(message_id, content_hash)

    client.on_connect = on_connect
    client.on_message = on_message


__all__ = [
    "DEFAULT_DRAIN_BATCH_SIZE",
    "OutboxStats",
    "SqliteOutbox",
    "add_security_arguments",
    "configure_commit_receipts",
    "configure_security",
    "default_outbox_path",
    "stable_client_id",
]
