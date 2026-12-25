from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.access_change_input import AccessChangeInput
    from ..models.access_change_person import AccessChangePerson
    from ..models.access_change_rule import AccessChangeRule
    from ..models.access_change_warning import AccessChangeWarning
    from ..models.access_record_group import AccessRecordGroup


T = TypeVar("T", bound="AccessChangePreview")


@_attrs_define
class AccessChangePreview:
    """Who gains and who loses what if the change is approved.

    A preview that was cancelled or could not be made has ``cancelled`` or
    ``error`` instead.

        Attributes:
            cancelled (bool | None | Unset):
            change_set_id (None | str | Unset):
            error (None | str | Unset):
            groups (list[AccessRecordGroup] | None | Unset):
            inputs (list[AccessChangeInput] | None | Unset):
            kind (None | str | Unset):
            new_keys (int | None | Unset): How many keys the change would add to dimensions.
            people (list[AccessChangePerson] | None | Unset):
            rules (list[AccessChangeRule] | None | Unset):
            warnings (list[AccessChangeWarning] | None | Unset):
    """

    cancelled: bool | None | Unset = UNSET
    change_set_id: None | str | Unset = UNSET
    error: None | str | Unset = UNSET
    groups: list[AccessRecordGroup] | None | Unset = UNSET
    inputs: list[AccessChangeInput] | None | Unset = UNSET
    kind: None | str | Unset = UNSET
    new_keys: int | None | Unset = UNSET
    people: list[AccessChangePerson] | None | Unset = UNSET
    rules: list[AccessChangeRule] | None | Unset = UNSET
    warnings: list[AccessChangeWarning] | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        cancelled: bool | None | Unset
        if isinstance(self.cancelled, Unset):
            cancelled = UNSET
        else:
            cancelled = self.cancelled

        change_set_id: None | str | Unset
        if isinstance(self.change_set_id, Unset):
            change_set_id = UNSET
        else:
            change_set_id = self.change_set_id

        error: None | str | Unset
        if isinstance(self.error, Unset):
            error = UNSET
        else:
            error = self.error

        groups: list[dict[str, Any]] | None | Unset
        if isinstance(self.groups, Unset):
            groups = UNSET
        elif isinstance(self.groups, list):
            groups = []
            for groups_type_0_item_data in self.groups:
                groups_type_0_item = groups_type_0_item_data.to_dict()
                groups.append(groups_type_0_item)

        else:
            groups = self.groups

        inputs: list[dict[str, Any]] | None | Unset
        if isinstance(self.inputs, Unset):
            inputs = UNSET
        elif isinstance(self.inputs, list):
            inputs = []
            for inputs_type_0_item_data in self.inputs:
                inputs_type_0_item = inputs_type_0_item_data.to_dict()
                inputs.append(inputs_type_0_item)

        else:
            inputs = self.inputs

        kind: None | str | Unset
        if isinstance(self.kind, Unset):
            kind = UNSET
        else:
            kind = self.kind

        new_keys: int | None | Unset
        if isinstance(self.new_keys, Unset):
            new_keys = UNSET
        else:
            new_keys = self.new_keys

        people: list[dict[str, Any]] | None | Unset
        if isinstance(self.people, Unset):
            people = UNSET
        elif isinstance(self.people, list):
            people = []
            for people_type_0_item_data in self.people:
                people_type_0_item = people_type_0_item_data.to_dict()
                people.append(people_type_0_item)

        else:
            people = self.people

        rules: list[dict[str, Any]] | None | Unset
        if isinstance(self.rules, Unset):
            rules = UNSET
        elif isinstance(self.rules, list):
            rules = []
            for rules_type_0_item_data in self.rules:
                rules_type_0_item = rules_type_0_item_data.to_dict()
                rules.append(rules_type_0_item)

        else:
            rules = self.rules

        warnings: list[dict[str, Any]] | None | Unset
        if isinstance(self.warnings, Unset):
            warnings = UNSET
        elif isinstance(self.warnings, list):
            warnings = []
            for warnings_type_0_item_data in self.warnings:
                warnings_type_0_item = warnings_type_0_item_data.to_dict()
                warnings.append(warnings_type_0_item)

        else:
            warnings = self.warnings

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if cancelled is not UNSET:
            field_dict["cancelled"] = cancelled
        if change_set_id is not UNSET:
            field_dict["change_set_id"] = change_set_id
        if error is not UNSET:
            field_dict["error"] = error
        if groups is not UNSET:
            field_dict["groups"] = groups
        if inputs is not UNSET:
            field_dict["inputs"] = inputs
        if kind is not UNSET:
            field_dict["kind"] = kind
        if new_keys is not UNSET:
            field_dict["new_keys"] = new_keys
        if people is not UNSET:
            field_dict["people"] = people
        if rules is not UNSET:
            field_dict["rules"] = rules
        if warnings is not UNSET:
            field_dict["warnings"] = warnings

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.access_change_input import AccessChangeInput  # noqa: PLC0415
        from ..models.access_change_person import AccessChangePerson  # noqa: PLC0415
        from ..models.access_change_rule import AccessChangeRule  # noqa: PLC0415
        from ..models.access_change_warning import AccessChangeWarning  # noqa: PLC0415
        from ..models.access_record_group import AccessRecordGroup  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_cancelled(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        cancelled = _parse_cancelled(d.pop("cancelled", UNSET))

        def _parse_change_set_id(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        change_set_id = _parse_change_set_id(d.pop("change_set_id", UNSET))

        def _parse_error(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        error = _parse_error(d.pop("error", UNSET))

        def _parse_groups(data: object) -> list[AccessRecordGroup] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                groups_type_0 = []
                _groups_type_0 = data
                for groups_type_0_item_data in _groups_type_0:
                    groups_type_0_item = AccessRecordGroup.from_dict(groups_type_0_item_data)

                    groups_type_0.append(groups_type_0_item)

                return groups_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[AccessRecordGroup] | None | Unset, data)

        groups = _parse_groups(d.pop("groups", UNSET))

        def _parse_inputs(data: object) -> list[AccessChangeInput] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                inputs_type_0 = []
                _inputs_type_0 = data
                for inputs_type_0_item_data in _inputs_type_0:
                    inputs_type_0_item = AccessChangeInput.from_dict(inputs_type_0_item_data)

                    inputs_type_0.append(inputs_type_0_item)

                return inputs_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[AccessChangeInput] | None | Unset, data)

        inputs = _parse_inputs(d.pop("inputs", UNSET))

        def _parse_kind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        kind = _parse_kind(d.pop("kind", UNSET))

        def _parse_new_keys(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        new_keys = _parse_new_keys(d.pop("new_keys", UNSET))

        def _parse_people(data: object) -> list[AccessChangePerson] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                people_type_0 = []
                _people_type_0 = data
                for people_type_0_item_data in _people_type_0:
                    people_type_0_item = AccessChangePerson.from_dict(people_type_0_item_data)

                    people_type_0.append(people_type_0_item)

                return people_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[AccessChangePerson] | None | Unset, data)

        people = _parse_people(d.pop("people", UNSET))

        def _parse_rules(data: object) -> list[AccessChangeRule] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                rules_type_0 = []
                _rules_type_0 = data
                for rules_type_0_item_data in _rules_type_0:
                    rules_type_0_item = AccessChangeRule.from_dict(rules_type_0_item_data)

                    rules_type_0.append(rules_type_0_item)

                return rules_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[AccessChangeRule] | None | Unset, data)

        rules = _parse_rules(d.pop("rules", UNSET))

        def _parse_warnings(data: object) -> list[AccessChangeWarning] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                warnings_type_0 = []
                _warnings_type_0 = data
                for warnings_type_0_item_data in _warnings_type_0:
                    warnings_type_0_item = AccessChangeWarning.from_dict(warnings_type_0_item_data)

                    warnings_type_0.append(warnings_type_0_item)

                return warnings_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[AccessChangeWarning] | None | Unset, data)

        warnings = _parse_warnings(d.pop("warnings", UNSET))

        access_change_preview = cls(
            cancelled=cancelled,
            change_set_id=change_set_id,
            error=error,
            groups=groups,
            inputs=inputs,
            kind=kind,
            new_keys=new_keys,
            people=people,
            rules=rules,
            warnings=warnings,
        )

        access_change_preview.additional_properties = d
        return access_change_preview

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
