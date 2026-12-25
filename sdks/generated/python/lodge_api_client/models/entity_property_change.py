from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="EntityPropertyChange")


@_attrs_define
class EntityPropertyChange:
    """
    Attributes:
        changed_on (datetime.datetime): When the new value began to hold in the world, from the source.
        project_id (UUID):
        value (Any): The value the property holds from changed_on.
        evidence (None | str | Unset): Where the change is known from.
        previous_since (datetime.datetime | None | Unset): When the value being replaced began to hold, if known.
            Without it, the old value is kept as holding just before the change, which the change itself establishes; no
            start date is invented.
    """

    changed_on: datetime.datetime
    project_id: UUID
    value: Any
    evidence: None | str | Unset = UNSET
    previous_since: datetime.datetime | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        changed_on = self.changed_on.isoformat()

        project_id = str(self.project_id)

        value = self.value

        evidence: None | str | Unset
        if isinstance(self.evidence, Unset):
            evidence = UNSET
        else:
            evidence = self.evidence

        previous_since: None | str | Unset
        if isinstance(self.previous_since, Unset):
            previous_since = UNSET
        elif isinstance(self.previous_since, datetime.datetime):
            previous_since = self.previous_since.isoformat()
        else:
            previous_since = self.previous_since

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "changed_on": changed_on,
                "project_id": project_id,
                "value": value,
            }
        )
        if evidence is not UNSET:
            field_dict["evidence"] = evidence
        if previous_since is not UNSET:
            field_dict["previous_since"] = previous_since

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        changed_on = datetime.datetime.fromisoformat(d.pop("changed_on"))

        project_id = UUID(d.pop("project_id"))

        value = d.pop("value")

        def _parse_evidence(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        evidence = _parse_evidence(d.pop("evidence", UNSET))

        def _parse_previous_since(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                previous_since_type_0 = datetime.datetime.fromisoformat(data)

                return previous_since_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        previous_since = _parse_previous_since(d.pop("previous_since", UNSET))

        entity_property_change = cls(
            changed_on=changed_on,
            project_id=project_id,
            value=value,
            evidence=evidence,
            previous_since=previous_since,
        )

        entity_property_change.additional_properties = d
        return entity_property_change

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
