"""Model read fences reuse a read only inside the fence that holds its locks."""

from sqlmodel import Session

from backend.modules.modeling.read_fence import begin_fenced_reads, fenced


def _counter():
    calls = []

    def read():
        calls.append(None)
        return {"floors": ["tuple"]}

    return calls, read


def test_outside_a_fence_every_call_reads_again():
    calls, read = _counter()
    session = Session()
    fenced(session, "head", read)
    fenced(session, "head", read)
    assert len(calls) == 2


def test_inside_a_fence_a_key_is_read_once_and_callers_get_copies():
    calls, read = _counter()
    session = Session()
    begin_fenced_reads(session)
    first = fenced(session, "head", read)
    first["floors"].append("changed by a caller")
    assert fenced(session, "head", read) == {"floors": ["tuple"]}
    fenced(session, "other", read)
    assert len(calls) == 2


def test_a_none_result_is_reused_and_a_new_fence_starts_empty():
    calls = []
    session = Session()
    begin_fenced_reads(session)
    fenced(session, "pinned", lambda: calls.append(None))
    fenced(session, "pinned", lambda: calls.append(None))
    begin_fenced_reads(session)
    fenced(session, "pinned", lambda: calls.append(None))
    assert len(calls) == 2
