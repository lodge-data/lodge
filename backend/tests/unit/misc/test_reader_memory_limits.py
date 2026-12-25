"""Reader memory admission is applied before loading application code."""

import io
import pickle
import resource
import sys

import pytest

from backend.core.agent.supervised_reads import reader_entry


class _Output(io.BytesIO):
    def close(self):
        pass


def test_reader_fails_closed_if_memory_limit_cannot_be_set(monkeypatch):
    output = _Output()
    calls = []
    monkeypatch.setattr(reader_entry.os, "dup", lambda _: 123)
    monkeypatch.setattr(reader_entry.os, "dup2", lambda *_: None)
    monkeypatch.setattr(reader_entry.os, "fdopen", lambda *_: output)

    def refuse():
        calls.append("limit")
        raise OSError("private platform error")

    def work():
        calls.append("work")
        return {"result": {}, "evidence": None}

    monkeypatch.setattr(reader_entry, "_set_reader_memory_limits", refuse, raising=False)
    monkeypatch.setattr(reader_entry, "_work", work)
    reader_entry.main()
    assert calls == ["limit"]
    assert pickle.loads(output.getvalue())["result"]["error"] == (
        "Reader could not complete the request."
    )
    assert b"private platform error" not in output.getvalue()


@pytest.mark.parametrize(
    ("existing", "expected"),
    [
        ((resource.RLIM_INFINITY, resource.RLIM_INFINITY), 2560 * 1024 * 1024),
        ((1024 * 1024 * 1024, 2 * 1024 * 1024 * 1024), 1024 * 1024 * 1024),
        ((resource.RLIM_INFINITY, 1024 * 1024 * 1024), 1024 * 1024 * 1024),
    ],
)
def test_linux_reader_memory_cap_preserves_stricter_limits(monkeypatch, existing, expected):
    calls = []
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(resource, "getrlimit", lambda _: existing)
    monkeypatch.setattr(resource, "setrlimit", lambda kind, limits: calls.append((kind, limits)))
    monkeypatch.setenv("OPENBLAS_NUM_THREADS", "64")
    monkeypatch.setenv("OMP_NUM_THREADS", "64")
    monkeypatch.setenv("MKL_NUM_THREADS", "64")
    monkeypatch.setenv("ARROW_DEFAULT_MEMORY_POOL", "jemalloc")
    monkeypatch.setattr(reader_entry, "_limit_malloc_arenas", lambda: calls.append("arenas"))
    reader_entry._set_reader_memory_limits()
    assert calls == ["arenas", (resource.RLIMIT_AS, (expected, expected))]
    assert reader_entry.os.environ["ARROW_DEFAULT_MEMORY_POOL"] == "system"
    assert reader_entry.os.environ["OPENBLAS_NUM_THREADS"] == "1"
    assert reader_entry.os.environ["OMP_NUM_THREADS"] == "1"
    assert reader_entry.os.environ["MKL_NUM_THREADS"] == "1"


def test_linux_reader_does_not_ignore_limit_failure(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(
        resource, "getrlimit", lambda _: (resource.RLIM_INFINITY, resource.RLIM_INFINITY)
    )

    def fail(*_args):
        raise OSError("limit unavailable")

    monkeypatch.setattr(resource, "setrlimit", fail)
    monkeypatch.setattr(reader_entry, "_limit_malloc_arenas", lambda: None)
    with pytest.raises(OSError, match="limit unavailable"):
        reader_entry._set_reader_memory_limits()


def test_non_linux_reader_leaves_host_limits_unchanged(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")

    def fail(*_args):
        pytest.fail("non-Linux reader changed the host resource limit")

    monkeypatch.setattr(resource, "setrlimit", fail)
    reader_entry._set_reader_memory_limits()


def test_linux_reader_refuses_to_run_without_its_arena_limit(monkeypatch):
    # Unbounded per-core malloc arenas reserve enough address space to abort the
    # reader natively under its ceiling, so a refused limit must fail closed.
    class _Libc:
        def __init__(self):
            self.calls = []

        def mallopt(self, option, value):
            self.calls.append((option, value))
            return 0

    libc = _Libc()
    monkeypatch.setattr("ctypes.CDLL", lambda _name: libc)
    with pytest.raises(OSError, match="arena limit"):
        reader_entry._limit_malloc_arenas()
    assert libc.calls == [(-8, 2)]
