from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.run_phase import RunPhase

T = TypeVar("T", bound="RunHealth")


@_attrs_define
class RunHealth:
    """The lifecycle half of a run, for embedding in a Read model.

    Attributes:
        attempt_count (int):
        blocked_reason (None | str):
        deadline_at (datetime.datetime | None):
        failure_kind (None | str):
        kind (str):
        lease_live (bool):
        max_attempts (int):
        phase (RunPhase): Phases the shared lifecycle understands, mapped from local statuses.

            Deliberately not a status vocabulary. Renaming ``completed`` to
            ``succeeded`` would touch CHECK constraints, API contracts, the UI and
            stored agent transcripts and buy nothing, so each subsystem keeps its own
            literals and declares how they map here.
        run_id (UUID):
        seconds_remaining (float | None):
        seconds_since_heartbeat (float | None):
        seconds_since_progress (float | None):
        stalled (bool):
        status (str):
        work_unit (str):
        work_units_done (int):
        work_units_total (int | None):
    """

    attempt_count: int
    blocked_reason: None | str
    deadline_at: datetime.datetime | None
    failure_kind: None | str
    kind: str
    lease_live: bool
    max_attempts: int
    phase: RunPhase
    run_id: UUID
    seconds_remaining: float | None
    seconds_since_heartbeat: float | None
    seconds_since_progress: float | None
    stalled: bool
    status: str
    work_unit: str
    work_units_done: int
    work_units_total: int | None
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        attempt_count = self.attempt_count

        blocked_reason: None | str
        blocked_reason = self.blocked_reason

        deadline_at: None | str
        if isinstance(self.deadline_at, datetime.datetime):
            deadline_at = self.deadline_at.isoformat()
        else:
            deadline_at = self.deadline_at

        failure_kind: None | str
        failure_kind = self.failure_kind

        kind = self.kind

        lease_live = self.lease_live

        max_attempts = self.max_attempts

        phase = self.phase.value

        run_id = str(self.run_id)

        seconds_remaining: float | None
        seconds_remaining = self.seconds_remaining

        seconds_since_heartbeat: float | None
        seconds_since_heartbeat = self.seconds_since_heartbeat

        seconds_since_progress: float | None
        seconds_since_progress = self.seconds_since_progress

        stalled = self.stalled

        status = self.status

        work_unit = self.work_unit

        work_units_done = self.work_units_done

        work_units_total: int | None
        work_units_total = self.work_units_total

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "attempt_count": attempt_count,
                "blocked_reason": blocked_reason,
                "deadline_at": deadline_at,
                "failure_kind": failure_kind,
                "kind": kind,
                "lease_live": lease_live,
                "max_attempts": max_attempts,
                "phase": phase,
                "run_id": run_id,
                "seconds_remaining": seconds_remaining,
                "seconds_since_heartbeat": seconds_since_heartbeat,
                "seconds_since_progress": seconds_since_progress,
                "stalled": stalled,
                "status": status,
                "work_unit": work_unit,
                "work_units_done": work_units_done,
                "work_units_total": work_units_total,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        attempt_count = d.pop("attempt_count")

        def _parse_blocked_reason(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        blocked_reason = _parse_blocked_reason(d.pop("blocked_reason"))

        def _parse_deadline_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                deadline_at_type_0 = datetime.datetime.fromisoformat(data)

                return deadline_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        deadline_at = _parse_deadline_at(d.pop("deadline_at"))

        def _parse_failure_kind(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        failure_kind = _parse_failure_kind(d.pop("failure_kind"))

        kind = d.pop("kind")

        lease_live = d.pop("lease_live")

        max_attempts = d.pop("max_attempts")

        phase = RunPhase(d.pop("phase"))

        run_id = UUID(d.pop("run_id"))

        def _parse_seconds_remaining(data: object) -> float | None:
            if data is None:
                return data
            return cast(float | None, data)

        seconds_remaining = _parse_seconds_remaining(d.pop("seconds_remaining"))

        def _parse_seconds_since_heartbeat(data: object) -> float | None:
            if data is None:
                return data
            return cast(float | None, data)

        seconds_since_heartbeat = _parse_seconds_since_heartbeat(d.pop("seconds_since_heartbeat"))

        def _parse_seconds_since_progress(data: object) -> float | None:
            if data is None:
                return data
            return cast(float | None, data)

        seconds_since_progress = _parse_seconds_since_progress(d.pop("seconds_since_progress"))

        stalled = d.pop("stalled")

        status = d.pop("status")

        work_unit = d.pop("work_unit")

        work_units_done = d.pop("work_units_done")

        def _parse_work_units_total(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        work_units_total = _parse_work_units_total(d.pop("work_units_total"))

        run_health = cls(
            attempt_count=attempt_count,
            blocked_reason=blocked_reason,
            deadline_at=deadline_at,
            failure_kind=failure_kind,
            kind=kind,
            lease_live=lease_live,
            max_attempts=max_attempts,
            phase=phase,
            run_id=run_id,
            seconds_remaining=seconds_remaining,
            seconds_since_heartbeat=seconds_since_heartbeat,
            seconds_since_progress=seconds_since_progress,
            stalled=stalled,
            status=status,
            work_unit=work_unit,
            work_units_done=work_units_done,
            work_units_total=work_units_total,
        )

        run_health.additional_properties = d
        return run_health

    @property
    def additional_keys(self) -> list[str]:
        return list(self.additional_properties.keys())

    def __getitem__(self, key: str) -> Any:
        return self.additional_properties[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.additional_properties[key] = value

    def __delitem__(self, key: str) -> None:
        del self.additional_properties[key]

    def __contains__(self, key: str) -> bool:
        return key in self.additional_properties
