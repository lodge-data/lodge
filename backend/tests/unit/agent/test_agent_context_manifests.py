from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.core.agent import compact as compact_module
from backend.core.agent.compact import SUMMARY_PREFIX, maybe_compact
from backend.core.ops.usage_introspection import UsageDetails


@pytest.mark.asyncio
async def test_compaction_summary_receives_complete_tool_evidence() -> None:
    calls: list[dict] = []

    class Completions:
        async def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="summary"))],
                usage=None,
            )

    client = SimpleNamespace(chat=SimpleNamespace(completions=Completions()))
    evidence = "prefix-" + ("x" * 3_000) + "-critical-tail-id-64"

    await compact_module._generate_summary(
        client,
        "test-model",
        [
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "function": {
                            "name": "query_project_sql",
                            "arguments": '{"cursor":"critical-cursor-after-200-chars"}',
                        }
                    }
                ],
            },
            {"role": "tool", "content": evidence},
        ],
    )

    rendered = calls[0]["messages"][1]["content"]
    assert evidence in rendered
    assert "critical-cursor-after-200-chars" in rendered


@pytest.mark.asyncio
async def test_auto_compaction_records_removed_context_manifest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_summary(*_args, **_kwargs):
        return "compact summary", UsageDetails(prompt_tokens=10, completion_tokens=2)

    monkeypatch.setattr(compact_module, "_generate_summary", fake_summary)
    messages = [
        {"role": "system", "content": "system"},
        *({"role": "user", "content": f"old {idx} " + ("x" * 100)} for idx in range(8)),
        *({"role": "assistant", "content": f"recent {idx}"} for idx in range(6)),
    ]

    compacted, was_compacted, usage = await maybe_compact(
        messages,
        client=object(),  # type: ignore[arg-type]
        model="test-model",
        context_window=200,
    )

    assert was_compacted is True
    assert usage == UsageDetails(prompt_tokens=10, completion_tokens=2)
    summary = compacted[-1]
    assert summary["content"] == f"{SUMMARY_PREFIX}\ncompact summary"
    assert summary["context_compaction"]["reason"] == "context_window"
    assert summary["context_compaction"]["removed_message_count"] == 14
    assert summary["context_compaction"]["kept_recent_message_count"] == 8
    assert summary["context_compaction"]["compacted_estimated_tokens"] > 0
    removed = summary["context_compaction"]["removed_messages"]
    assert [item["index"] for item in removed] == list(range(1, 15))
    assert {item["role"] for item in removed} == {"assistant", "user"}
    assert all(item["content_sha256"] for item in removed)


@pytest.mark.asyncio
async def test_forced_compaction_bypasses_host_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_summary(*_args, **_kwargs):
        return "fallback summary", UsageDetails(prompt_tokens=4, completion_tokens=1)

    monkeypatch.setattr(compact_module, "_generate_summary", fake_summary)
    messages = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "provider rejected this context"},
    ]

    unchanged, was_compacted, _usage = await maybe_compact(
        messages,
        client=object(),  # type: ignore[arg-type]
        model="test-model",
        context_window=1_000_000,
    )
    compacted, forced, usage = await maybe_compact(
        messages,
        client=object(),  # type: ignore[arg-type]
        model="test-model",
        context_window=1_000_000,
        force=True,
    )

    assert unchanged is messages
    assert was_compacted is False
    assert forced is True
    assert usage == UsageDetails(prompt_tokens=4, completion_tokens=1)
    assert compacted[-1]["content"] == f"{SUMMARY_PREFIX}\nfallback summary"
