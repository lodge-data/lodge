"""A teacher trace must be JSON-serializable for every provider shape.

Regression: the Codex transport returns usage as a ``SimpleNamespace`` whose
``prompt_tokens_details`` / ``completion_tokens_details`` are themselves
``SimpleNamespace``. The old coercion used ``vars()``, which is shallow, so the
nested objects survived into ``DocumentExtraction.teacher_traces`` and every
caller that dumped the model died with::

    TypeError: Object of type SimpleNamespace is not JSON serializable

That crashed the extraction batch script on its first successful write, so a
full-corpus run produced zero rows while appearing to make requests.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from backend.modules.ontology.foundry.extractor import _json_safe, _teacher_trace


def _codex_usage() -> SimpleNamespace:
    return SimpleNamespace(
        prompt_tokens=1873,
        completion_tokens=2704,
        total_tokens=4577,
        prompt_tokens_details=SimpleNamespace(cached_tokens=0),
        completion_tokens_details=SimpleNamespace(reasoning_tokens=184),
    )


def test_nested_namespace_usage_is_serializable() -> None:
    trace = _teacher_trace(
        document_id="doc-1",
        provider="chatgpt-codex",
        model="gpt-5.6-luna",
        prompt_version="er-v7",
        request={"model": "gpt-5.6-luna"},
        raw_response="{}",
        response=SimpleNamespace(
            id="resp_1",
            model="gpt-5.6-luna",
            created=1,
            usage=_codex_usage(),
            choices=[SimpleNamespace(finish_reason="stop")],
        ),
        parsed_response=None,
        error=None,
    )

    encoded = json.dumps(trace, sort_keys=True)
    usage = trace["response_metadata"]["usage"]
    assert usage["prompt_tokens_details"] == {"cached_tokens": 0}
    assert usage["completion_tokens_details"] == {"reasoning_tokens": 184}
    assert "cached_tokens" in encoded
    assert trace["response_metadata"]["finish_reason"] == "stop"


def test_trace_survives_a_response_with_no_usage() -> None:
    trace = _teacher_trace(
        document_id="doc-2",
        provider="chatgpt-codex",
        model="gpt-5.6-luna",
        prompt_version="er-v7",
        request={},
        raw_response="",
        response=SimpleNamespace(id=None, model=None, created=None, usage=None, choices=[]),
        parsed_response=None,
        error="boom",
    )

    json.dumps(trace, sort_keys=True)
    assert trace["response_metadata"]["usage"] is None
    assert trace["response_metadata"]["finish_reason"] is None


class _PydanticUsage(BaseModel):
    prompt_tokens: int
    completion_tokens: int


def test_pydantic_usage_still_uses_model_dump() -> None:
    """The OpenAI SDK returns pydantic models; that path must not regress."""

    trace = _teacher_trace(
        document_id="doc-3",
        provider="openai",
        model="gpt-4",
        prompt_version="er-v7",
        request={},
        raw_response="",
        response=SimpleNamespace(
            id="r",
            model="m",
            created=0,
            usage=_PydanticUsage(prompt_tokens=5, completion_tokens=7),
            choices=[],
        ),
        parsed_response=None,
        error=None,
    )

    json.dumps(trace, sort_keys=True)
    assert trace["response_metadata"]["usage"] == {"prompt_tokens": 5, "completion_tokens": 7}


@pytest.mark.parametrize(
    "value,expected",
    [
        (None, None),
        ("s", "s"),
        (3, 3),
        (1.5, 1.5),
        (True, True),
        ({"a": SimpleNamespace(b=1)}, {"a": {"b": 1}}),
        ([SimpleNamespace(b=1)], [{"b": 1}]),
        (SimpleNamespace(a=SimpleNamespace(b=SimpleNamespace(c=2))), {"a": {"b": {"c": 2}}}),
    ],
)
def test_json_safe_coerces_recursively(value: object, expected: object) -> None:
    assert _json_safe(value) == expected
    json.dumps(_json_safe(value))


def test_json_safe_never_raises_on_exotic_objects() -> None:
    """A trace must never be the reason a good extraction is lost."""

    class Exotic:
        __slots__ = ()

        def __repr__(self) -> str:
            return "<exotic>"

    assert _json_safe(Exotic()) == "<exotic>"
    json.dumps(_json_safe(Exotic()))
