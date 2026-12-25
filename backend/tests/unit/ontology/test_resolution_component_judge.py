from __future__ import annotations

import gc
import json
import stat
import uuid
import weakref
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.modules.ontology.identity_resolution.candidates.component_judge import (
    adjudicate_component_packets,
)
from backend.modules.ontology.identity_resolution.outcomes import DISTINCT, SAME_ENTITY


class _Completions:
    def __init__(self, disputed_key: str) -> None:
        self.disputed_key = disputed_key
        self.roles: list[str] = []
        self.response_formats: list[dict] = []

    def create(self, **kwargs):
        system = kwargs["messages"][0]["content"]
        role = next(role for role in ("standard", "skeptical", "arbiter") if role in system)
        self.roles.append(role)
        self.response_formats.append(kwargs["response_format"])
        packet = json.loads(kwargs["messages"][1]["content"])
        decisions = []
        for pair in packet["pairs"]:
            outcome = DISTINCT
            if pair["pair_key"] == self.disputed_key:
                outcome = DISTINCT if role == "skeptical" else SAME_ENTITY
            decisions.append(
                {
                    "pair_key": pair["pair_key"],
                    "outcome": outcome,
                    "confidence": 0.99,
                    "rationale": role,
                }
            )
        message = SimpleNamespace(content=json.dumps({"decisions": decisions}))
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


class _MalformedThenValidCompletions(_Completions):
    def __init__(self) -> None:
        super().__init__("")
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        if self.calls == 1:
            message = SimpleNamespace(content="{malformed")
            return SimpleNamespace(choices=[SimpleNamespace(message=message)])
        return super().create(**kwargs)


def _entity(entity_id: uuid.UUID, name: str):
    return SimpleNamespace(
        id=entity_id,
        canonical_name=name,
        entity_type="organization",
        aliases=[],
        properties={},
        context_summary="",
    )


def test_component_judge_arbitrates_only_disagreements_and_reports_progress() -> None:
    first, second, third = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    disputed = ":".join(sorted((str(first), str(second))))
    agreed = ":".join(sorted((str(second), str(third))))
    completions = _Completions(disputed)
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    progress: list[int] = []

    result = adjudicate_component_packets(
        client=client,
        model="gpt-5.3-codex",
        entities=[_entity(first, "A"), _entity(second, "B"), _entity(third, "C")],
        pair_keys={disputed, agreed},
        concurrency=4,
        on_scored=progress.append,
    )

    assert result.packet_count == 1
    assert result.arbitration_count == 1
    assert result.outcomes[disputed].outcome == SAME_ENTITY
    assert result.outcomes[agreed].outcome == DISTINCT
    assert "arbiter=same_entity" in result.outcomes[disputed].rationale
    assert completions.roles.count("standard") == 1
    assert completions.roles.count("skeptical") == 1
    assert completions.roles.count("arbiter") == 1
    assert progress == [2]
    schema = completions.response_formats[0]["json_schema"]["schema"]
    item = schema["properties"]["decisions"]["items"]
    assert completions.response_formats[0]["type"] == "json_schema"
    assert set(item["properties"]["pair_key"]["enum"]) == {disputed, agreed}
    assert set(item["properties"]["outcome"]["enum"]) == {
        "distinct",
        "insufficient_context",
        "same_entity",
        "specialization_left_to_right",
        "specialization_right_to_left",
    }
    assert item["additionalProperties"] is False


def test_component_judge_bounds_packet_edges() -> None:
    ids = [uuid.uuid4() for _ in range(6)]
    pairs = {
        ":".join(sorted((str(ids[index]), str(ids[index + 1]))))
        for index in range(len(ids) - 1)
    }
    completions = _Completions("")
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))

    result = adjudicate_component_packets(
        client=client,
        model="gpt-5.3-codex",
        entities=[_entity(entity_id, str(index)) for index, entity_id in enumerate(ids)],
        pair_keys=pairs,
        concurrency=4,
        packet_edges=2,
    )

    assert result.packet_count == 3
    assert set(result.outcomes) == pairs
    assert completions.roles.count("arbiter") == 0


def test_component_judge_retries_malformed_json_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, second = uuid.uuid4(), uuid.uuid4()
    pair = ":".join(sorted((str(first), str(second))))
    completions = _MalformedThenValidCompletions()
    sleeps: list[float] = []
    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.candidates.component_judge.time.sleep",
        sleeps.append,
    )

    result = adjudicate_component_packets(
        client=SimpleNamespace(chat=SimpleNamespace(completions=completions)),
        model="gpt-5.5",
        entities=[_entity(first, "A"), _entity(second, "B")],
        pair_keys={pair},
        concurrency=1,
    )

    assert result.outcomes[pair].outcome == DISTINCT
    assert completions.calls == 3
    assert sleeps == [0.5]


def test_component_judge_checkpoints_and_reuses_completed_packets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LODGE_LLM_JUDGE_CACHE_DIR", str(tmp_path))
    ids = [uuid.uuid4() for _ in range(4)]
    pairs = {
        ":".join(sorted((str(ids[index]), str(ids[index + 1]))))
        for index in range(len(ids) - 1)
    }
    entities = [_entity(entity_id, str(index)) for index, entity_id in enumerate(ids)]
    first_completions = _Completions("")
    first = adjudicate_component_packets(
        client=SimpleNamespace(chat=SimpleNamespace(completions=first_completions)),
        model="gpt-5.5",
        entities=entities,
        pair_keys=pairs,
        concurrency=1,
        packet_edges=1,
    )

    cache_path = next(tmp_path.glob("component-judgments-*.jsonl"))
    assert len(cache_path.read_text().splitlines()) == 3
    assert stat.S_IMODE(cache_path.stat().st_mode) == 0o600

    cached_completions = _Completions("")
    progress: list[int] = []
    second = adjudicate_component_packets(
        client=SimpleNamespace(chat=SimpleNamespace(completions=cached_completions)),
        model="gpt-5.5",
        entities=entities,
        pair_keys=pairs,
        concurrency=1,
        on_scored=progress.append,
        packet_edges=1,
    )

    assert second.outcomes == first.outcomes
    assert cached_completions.roles == []
    assert sum(progress) == len(pairs)


def test_completed_packet_response_cycles_are_reclaimed_during_scoring() -> None:
    class Response:
        def __init__(self, result):
            self.choices = result.choices
            self.response_stream = self
            self.body = bytearray(64 * 1024)

    references: list[weakref.ReferenceType] = []

    class Completions(_Completions):
        def create(self, **kwargs):
            response = Response(super().create(**kwargs))
            references.append(weakref.ref(response))
            return response

    entities = [_entity(uuid.UUID(int=i + 1), f"Team {i}") for i in range(72)]
    pairs = {f"{a.id}:{b.id}" for a, b in zip(entities[::2], entities[1::2])}
    retained: list[int] = []
    client = SimpleNamespace(chat=SimpleNamespace(completions=Completions("")))
    was_enabled = gc.isenabled()
    gc.disable()  # Model a long-lived heap that postpones full-generation collection.
    try:
        result = adjudicate_component_packets(
            client=client,
            model="gpt-5.6-luna",
            entities=entities,
            pair_keys=pairs,
            concurrency=1,
            on_scored=lambda _: retained.append(sum(ref() is not None for ref in references)),
        )
        assert len(result.outcomes) == len(pairs)
        assert all(row.outcome == DISTINCT for row in result.outcomes.values())
        assert retained[23] >= 48
        assert retained[24] < 50  # Collection happens before the entire run finishes.
        assert not any(ref() is not None for ref in references)
    finally:
        if was_enabled:
            gc.enable()
        gc.collect()
