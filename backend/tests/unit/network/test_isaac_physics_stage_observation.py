from __future__ import annotations

from types import SimpleNamespace

from integrations.isaac_sim import physics_stage_observation as module


class _Writer:
    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []

    def emit(self, kind: str, **payload: object) -> None:
        self.events.append({"kind": kind, **payload})


class _Fleet:
    def __init__(self) -> None:
        self.observers = [SimpleNamespace(config=SimpleNamespace(active_viewpoint=None))]
        self.samples = 0

    def __bool__(self) -> bool:
        return True

    def sample(self, _frame: int, *, emit_environment, **_kwargs: object) -> None:
        self.samples += 1
        emit_environment(
            "target-1",
            "/World/Target/body",
            "observer-1",
            0.9,
            SimpleNamespace(position_noise_m=(0.0, 0.0, 0.0)),
            None,
        )

    def report(self) -> list[dict[str, object]]:
        return [{"observer_entity_id": "observer-1", "sample_count": self.samples}]


def test_fixed_observers_emit_source_attributed_bound_stage_evidence(monkeypatch) -> None:
    fleet = _Fleet()
    monkeypatch.setattr(module.ObserverFleetRuntime, "prepare", lambda *_args: fleet)
    monkeypatch.setattr(
        module,
        "bound_stage_entities",
        lambda *_args: [{"entity_id": "target-1", "prim_path": "/World/Target/body"}],
    )
    monkeypatch.setattr(module, "physx_raycast_closest", lambda: object())
    monkeypatch.setattr(
        module,
        "_world_observation",
        lambda _stage, **kwargs: {
            "entity_id": kwargs["entity_id"],
            "observer_entity_id": kwargs["observer_entity_id"],
            "position_m": [1.0, 2.0, 3.0],
        },
    )
    monkeypatch.setattr(module, "apply_position_noise", lambda *_args: None)
    monkeypatch.setattr(module, "apply_identity_model", lambda *_args: None)
    steps: list[int] = []
    writer = _Writer()

    report = module.sample_stage_visibility(
        request={},
        scene={
            "root_frame_entity_id": "room-1",
            "entities": [{"id": "target-1"}],
        },
        stage=object(),
        frames=2,
        step=lambda: steps.append(1),
        writer=writer,  # type: ignore[arg-type]
    )

    assert len(steps) == 2
    assert len(writer.events) == 2
    assert report["observed_entity_ids"] == ["target-1"]
    assert report["observed_entity_ids_by_observer"] == {
        "observer-1": ["target-1"]
    }
    assert report["observers"] == [
        {"observer_entity_id": "observer-1", "sample_count": 2}
    ]
