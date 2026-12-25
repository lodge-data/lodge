"""The broker: the only way out of a sandbox with no network namespace.

These drive the real socket, because the point of the design is that the
transport is the boundary -- a test that stubs it out would prove nothing
about the thing being relied on.
"""

import json
import socket
import uuid

import lodge_egress
import pytest

from backend.core.sandbox import egress
from backend.core.sandbox.egress_broker import EgressBroker

pytestmark = pytest.mark.unit


# sock_dir comes from this package's conftest.py.


@pytest.fixture
def public_dns(monkeypatch):
    monkeypatch.setattr(egress, "resolve_is_public", lambda host: True)


def _call(broker: EgressBroker, payload: dict) -> dict:
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    conn.settimeout(10)
    try:
        conn.connect(str(broker.socket_path))
        conn.sendall(json.dumps(payload).encode() + b"\n")
        chunks = []
        while True:
            chunk = conn.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
            if chunk.endswith(b"\n"):
                break
    finally:
        conn.close()
    return json.loads(b"".join(chunks).decode())


def _broker(sock_dir, **kwargs) -> EgressBroker:
    return EgressBroker(
        socket_path=sock_dir / "egress.sock",
        conversation_id=kwargs.pop("conversation_id", uuid.uuid4()),
        unattended=kwargs.pop("unattended", False),
        project_allowlist=kwargs.pop("project_allowlist", frozenset()),
    )


def test_allowlisted_host_is_fetched(sock_dir, monkeypatch, public_dns, redis_client):
    monkeypatch.setattr(
        lodge_egress,
        "fetch",
        lambda url, **kw: lodge_egress.FetchResult(
            status=200, url=url, headers={"x": "1"}, body=b"roster"
        ),
    )
    with _broker(sock_dir, project_allowlist=frozenset({"uwbadgers.com"})) as broker:
        reply = _call(broker, {"url": "https://uwbadgers.com/r"})

    assert reply["ok"] is True
    assert reply["status"] == 200
    import base64

    assert base64.b64decode(reply["body_b64"]) == b"roster"


def test_unattended_run_is_refused_without_a_prompt(sock_dir, public_dns, redis_client):
    """Nobody can answer, so this must come back immediately rather than
    parking on an approval the run would wait out."""
    with _broker(sock_dir, unattended=True) as broker:
        reply = _call(broker, {"url": "https://uwbadgers.com/r"})

    assert reply["ok"] is False
    assert "project allowlist" in reply["error"]


def test_private_target_is_refused(sock_dir, monkeypatch, redis_client):
    monkeypatch.setattr(egress, "resolve_is_public", lambda host: False)
    with _broker(sock_dir) as broker:
        reply = _call(broker, {"url": "http://169.254.169.254/latest/meta-data/"})

    assert reply["ok"] is False
    assert "private network" in reply["error"]


def test_malformed_request_does_not_kill_the_broker(
    sock_dir, monkeypatch, public_dns, redis_client
):
    monkeypatch.setattr(
        lodge_egress,
        "fetch",
        lambda url, **kw: lodge_egress.FetchResult(status=200, url=url, headers={}, body=b"ok"),
    )
    with _broker(sock_dir, project_allowlist=frozenset({"uwbadgers.com"})) as broker:
        bad = _call(broker, {"not": "a url"})
        assert bad["ok"] is False
        # Still serving afterwards: one bad request from sandboxed code
        # must not take egress down for the rest of the run.
        good = _call(broker, {"url": "https://uwbadgers.com/r"})
        assert good["ok"] is True


def test_socket_is_removed_when_the_run_ends(sock_dir, redis_client):
    broker = _broker(sock_dir)
    with broker:
        assert broker.socket_path.exists()
    assert not broker.socket_path.exists()


def test_socket_is_not_world_accessible(sock_dir, redis_client):
    with _broker(sock_dir) as broker:
        mode = broker.socket_path.stat().st_mode & 0o777
    assert mode == 0o660


def test_fetched_hosts_are_reported(sock_dir, monkeypatch, public_dns, redis_client):
    monkeypatch.setattr(
        lodge_egress,
        "fetch",
        lambda url, **kw: lodge_egress.FetchResult(status=200, url=url, headers={}, body=b""),
    )
    with _broker(sock_dir, project_allowlist=frozenset({"uwbadgers.com"})) as broker:
        _call(broker, {"url": "https://uwbadgers.com/a"})
        _call(broker, {"url": "https://uwbadgers.com/b"})
        assert broker.hosts_fetched == ["uwbadgers.com"]


# --- approval flow ------------------------------------------------------


def test_new_host_prompts_and_proceeds_once_approved(
    sock_dir, monkeypatch, public_dns, redis_client
):
    """The whole point of the gate: an unapproved host parks on an
    operator prompt, and the fetch resumes with the answer."""
    from backend.core.agent import approvals

    monkeypatch.setattr(
        lodge_egress,
        "fetch",
        lambda url, **kw: (
            kw["authorizer"](url)
            and lodge_egress.FetchResult(status=200, url=url, headers={}, body=b"roster")
        ),
    )
    conversation_id = uuid.uuid4()
    approvals.mark_listener(conversation_id)

    def answer_when_asked():
        import time

        for _ in range(200):
            pending = approvals.pending_for_conversation(conversation_id)
            if pending:
                approvals.resolve(pending[0].request_id, decision=approvals.APPROVE_SESSION)
                return
            time.sleep(0.02)

    import threading

    with _broker(sock_dir, conversation_id=conversation_id) as broker:
        threading.Thread(target=answer_when_asked, daemon=True).start()
        reply = _call(broker, {"url": "https://uwbadgers.com/r"})

    assert reply["ok"] is True
    # APPROVE_SESSION means the host is remembered for the chat, so a
    # crawl does not re-prompt for every page.
    assert egress.is_allowed_for_conversation(str(conversation_id), "uwbadgers.com")


def test_denied_host_is_not_fetched_and_not_remembered(
    sock_dir, monkeypatch, public_dns, redis_client
):
    from backend.core.agent import approvals

    monkeypatch.setattr(
        lodge_egress,
        "fetch",
        lambda url, **kw: (
            kw["authorizer"](url)
            and lodge_egress.FetchResult(status=200, url=url, headers={}, body=b"")
        ),
    )
    conversation_id = uuid.uuid4()
    approvals.mark_listener(conversation_id)

    def deny_when_asked():
        import time

        for _ in range(200):
            pending = approvals.pending_for_conversation(conversation_id)
            if pending:
                approvals.resolve(pending[0].request_id, decision=approvals.DENY)
                return
            time.sleep(0.02)

    import threading

    with _broker(sock_dir, conversation_id=conversation_id) as broker:
        threading.Thread(target=deny_when_asked, daemon=True).start()
        reply = _call(broker, {"url": "https://evil.example.com/x"})

    assert reply["ok"] is False
    assert "did not approve" in reply["error"]
    assert not egress.is_allowed_for_conversation(str(conversation_id), "evil.example.com")
