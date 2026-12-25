from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.resolution_decision_stats_active_runs_by_type import ResolutionDecisionStatsActiveRunsByType
    from ..models.resolution_decision_stats_by_status import ResolutionDecisionStatsByStatus
    from ..models.resolution_decision_stats_proposed_by_type import ResolutionDecisionStatsProposedByType


T = TypeVar("T", bound="ResolutionDecisionStats")


@_attrs_define
class ResolutionDecisionStats:
    """
    Attributes:
        active_runs_by_type (ResolutionDecisionStatsActiveRunsByType): Most advanced unfinished run status (running,
            cancelling, queued, pending) keyed by entity type. Types with no unfinished run are absent.
        by_status (ResolutionDecisionStatsByStatus): Decision counts keyed by status.
        proposed_by_type (ResolutionDecisionStatsProposedByType): Open proposals keyed by entity type.
    """

    active_runs_by_type: ResolutionDecisionStatsActiveRunsByType
    by_status: ResolutionDecisionStatsByStatus
    proposed_by_type: ResolutionDecisionStatsProposedByType
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        active_runs_by_type = self.active_runs_by_type.to_dict()

        by_status = self.by_status.to_dict()

        proposed_by_type = self.proposed_by_type.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "active_runs_by_type": active_runs_by_type,
                "by_status": by_status,
                "proposed_by_type": proposed_by_type,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.resolution_decision_stats_active_runs_by_type import ResolutionDecisionStatsActiveRunsByType  # noqa: PLC0415
        from ..models.resolution_decision_stats_by_status import ResolutionDecisionStatsByStatus  # noqa: PLC0415
        from ..models.resolution_decision_stats_proposed_by_type import ResolutionDecisionStatsProposedByType  # noqa: PLC0415

        d = dict(src_dict)
        active_runs_by_type = ResolutionDecisionStatsActiveRunsByType.from_dict(d.pop("active_runs_by_type"))

        by_status = ResolutionDecisionStatsByStatus.from_dict(d.pop("by_status"))

        proposed_by_type = ResolutionDecisionStatsProposedByType.from_dict(d.pop("proposed_by_type"))

        resolution_decision_stats = cls(
            active_runs_by_type=active_runs_by_type,
            by_status=by_status,
            proposed_by_type=proposed_by_type,
        )

        resolution_decision_stats.additional_properties = d
        return resolution_decision_stats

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
