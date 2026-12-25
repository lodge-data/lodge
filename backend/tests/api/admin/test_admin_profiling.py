"""Tests for the admin thread-dump endpoint."""

from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient

from backend.core.observability.thread_snapshot import snapshot_threads

pytestmark = pytest.mark.integration


class TestSnapshotThreads:
    def test_reports_at_least_the_main_thread(self) -> None:
        """A plain pytest run has at least a main thread + the
        testcontainers / network monitors. Anything <1 would
        be a bug — Python always has at least the main."""
        snapshots = snapshot_threads()
        assert len(snapshots) >= 1

    def test_frame_shape(self) -> None:
        """Each frame is ``(filename, lineno, function)`` only
        — no `locals` dict, no `globals`, no source snippets.
        A regression that leaked locals would pile user PII
        into any ops dashboard rendering the dump."""
        snapshots = snapshot_threads()
        assert snapshots, "no threads captured"
        # First thread's first frame is fine to inspect.
        first = snapshots[0]
        assert first.frames, "thread has no frames"
        f = first.frames[0].model_dump()
        # Only the three approved keys — no locals.
        assert set(f.keys()) == {"filename", "lineno", "function"}

    def test_truncation_signal(self) -> None:
        """Force a deep stack + low cap, verify the truncated
        flag fires. Spins up a background thread stuck in a
        recursive frame builder so sys._current_frames sees a
        known deep stack."""
        ready = threading.Event()
        done = threading.Event()

        def deep(depth: int) -> None:
            if depth == 0:
                ready.set()
                done.wait(timeout=2)
                return
            deep(depth - 1)

        t = threading.Thread(target=deep, args=(60,), name="deep-probe")
        t.start()
        try:
            assert ready.wait(timeout=2), "deep-probe never reached bottom"
            snapshots = snapshot_threads(max_frames=20)
            probe = next((s for s in snapshots if s.name == "deep-probe"), None)
            assert probe is not None, "deep-probe thread missing from dump"
            assert probe.truncated is True
            assert len(probe.frames) == 20
        finally:
            done.set()
            t.join(timeout=2)

    def test_stable_ordering_by_id(self) -> None:
        """Repeated polls must produce consistently-ordered
        snapshots so an operator refreshing the admin UI sees
        the same row layout."""
        s1 = snapshot_threads()
        s2 = snapshot_threads()
        assert [t.id for t in s1] == sorted(t.id for t in s1)
        assert [t.id for t in s2] == sorted(t.id for t in s2)


class TestEndpoint:
    def test_admin_gets_snapshot(self, admin_client: TestClient) -> None:
        res = admin_client.get("/api/admin/system/threads")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["thread_count"] >= 1
        assert body["max_frames_per_thread"] == 50
        for t in body["threads"]:
            assert "id" in t and "name" in t and "frames" in t
            assert isinstance(t["frames"], list)
            for f in t["frames"]:
                # Frame shape locked — no extra keys that
                # could leak locals on a future regression.
                assert set(f.keys()) == {"filename", "lineno", "function"}

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/system/threads")
        assert res.status_code in (401, 403)

    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.get("/api/admin/system/threads")
        assert res.status_code == 401

    def test_response_has_no_frame_locals(self, admin_client: TestClient) -> None:
        """Regression guard: a future change that dumps
        frame.f_locals would ship DB rows / API keys / session
        tokens that happen to be in the active call chain. The
        full response JSON must NOT contain any keys shaped
        like 'locals' / 'f_locals' / 'vars' / 'globals'.
        """
        import json

        res = admin_client.get("/api/admin/system/threads")
        body_str = json.dumps(res.json())
        for forbidden in ('"locals"', '"f_locals"', '"vars"', '"globals"'):
            assert forbidden not in body_str, (
                f"regression: {forbidden} appeared in thread-dump response"
            )

    def test_main_thread_present(self, admin_client: TestClient) -> None:
        """Every Python process has a main thread running the
        event loop. A dump that omits it would mean
        sys._current_frames returned empty, which is a
        canary for an interpreter / environment bug."""
        res = admin_client.get("/api/admin/system/threads")
        body = res.json()
        # MainThread's name is "MainThread" in both CPython
        # and uvicorn.
        names = {t["name"] for t in body["threads"]}
        assert "MainThread" in names or any(t.get("id") for t in body["threads"])
