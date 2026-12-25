from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.direct_observation_input_source_locator_type_0 import DirectObservationInputSourceLocatorType0


T = TypeVar("T", bound="DirectObservationInput")


@_attrs_define
class DirectObservationInput:
    """
    Attributes:
        evidence (str):
        observed_at (datetime.datetime): When the source reported the value: when it was read or researched.
        value (Any):
        value_type (str):
        idempotency_key (None | str | Unset):
        source_locator (DirectObservationInputSourceLocatorType0 | None | Unset):
        valid_from (datetime.datetime | None | Unset): When the fact began to hold in the world (the date someone
            started a job, moved, or began a term), from the source or from research. Not when the source was read; that is
            observed_at. If neither gives a start date, ask the user rather than guessing.
        valid_to (datetime.datetime | None | Unset): When the fact stopped holding; omit while it still holds.
    """

    evidence: str
    observed_at: datetime.datetime
    value: Any
    value_type: str
    idempotency_key: None | str | Unset = UNSET
    source_locator: DirectObservationInputSourceLocatorType0 | None | Unset = UNSET
    valid_from: datetime.datetime | None | Unset = UNSET
    valid_to: datetime.datetime | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.direct_observation_input_source_locator_type_0 import DirectObservationInputSourceLocatorType0  # noqa: PLC0415

        evidence = self.evidence

        observed_at = self.observed_at.isoformat()

        value = self.value

        value_type = self.value_type

        idempotency_key: None | str | Unset
        if isinstance(self.idempotency_key, Unset):
            idempotency_key = UNSET
        else:
            idempotency_key = self.idempotency_key

        source_locator: dict[str, Any] | None | Unset
        if isinstance(self.source_locator, Unset):
            source_locator = UNSET
        elif isinstance(self.source_locator, DirectObservationInputSourceLocatorType0):
            source_locator = self.source_locator.to_dict()
        else:
            source_locator = self.source_locator

        valid_from: None | str | Unset
        if isinstance(self.valid_from, Unset):
            valid_from = UNSET
        elif isinstance(self.valid_from, datetime.datetime):
            valid_from = self.valid_from.isoformat()
        else:
            valid_from = self.valid_from

        valid_to: None | str | Unset
        if isinstance(self.valid_to, Unset):
            valid_to = UNSET
        elif isinstance(self.valid_to, datetime.datetime):
            valid_to = self.valid_to.isoformat()
        else:
            valid_to = self.valid_to

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "evidence": evidence,
                "observed_at": observed_at,
                "value": value,
                "value_type": value_type,
            }
        )
        if idempotency_key is not UNSET:
            field_dict["idempotency_key"] = idempotency_key
        if source_locator is not UNSET:
            field_dict["source_locator"] = source_locator
        if valid_from is not UNSET:
            field_dict["valid_from"] = valid_from
        if valid_to is not UNSET:
            field_dict["valid_to"] = valid_to

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.direct_observation_input_source_locator_type_0 import DirectObservationInputSourceLocatorType0  # noqa: PLC0415

        d = dict(src_dict)
        evidence = d.pop("evidence")

        observed_at = datetime.datetime.fromisoformat(d.pop("observed_at"))

        value = d.pop("value")

        value_type = d.pop("value_type")

        def _parse_idempotency_key(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        idempotency_key = _parse_idempotency_key(d.pop("idempotency_key", UNSET))

        def _parse_source_locator(data: object) -> DirectObservationInputSourceLocatorType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                source_locator_type_0 = DirectObservationInputSourceLocatorType0.from_dict(data)

                return source_locator_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(DirectObservationInputSourceLocatorType0 | None | Unset, data)

        source_locator = _parse_source_locator(d.pop("source_locator", UNSET))

        def _parse_valid_from(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                valid_from_type_0 = datetime.datetime.fromisoformat(data)

                return valid_from_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        valid_from = _parse_valid_from(d.pop("valid_from", UNSET))

        def _parse_valid_to(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                valid_to_type_0 = datetime.datetime.fromisoformat(data)

                return valid_to_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        valid_to = _parse_valid_to(d.pop("valid_to", UNSET))

        direct_observation_input = cls(
            evidence=evidence,
            observed_at=observed_at,
            value=value,
            value_type=value_type,
            idempotency_key=idempotency_key,
            source_locator=source_locator,
            valid_from=valid_from,
            valid_to=valid_to,
        )

        direct_observation_input.additional_properties = d
        return direct_observation_input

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
