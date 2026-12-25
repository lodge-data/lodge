from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.access_record_group import AccessRecordGroup
    from ..models.live_access_comparison import LiveAccessComparison
    from ..models.live_access_person import LiveAccessPerson
    from ..models.live_access_record import LiveAccessRecord
    from ..models.live_access_record_line import LiveAccessRecordLine
    from ..models.live_access_subject import LiveAccessSubject
    from ..models.live_access_warning import LiveAccessWarning


T = TypeVar("T", bound="LiveAccessResult")


@_attrs_define
class LiveAccessResult:
    """What people can open now, as the database enforces it.

    ``view`` says which fields are present: ``people`` and ``warnings`` in the
    summary, ``person`` and ``records`` in the person view, ``record`` and
    ``people`` in the record view. A cancelled read has only ``cancelled``.

        Attributes:
            cancelled (bool | None | Unset):
            groups (list[AccessRecordGroup] | None | Unset):
            kind (None | str | Unset):
            people (list[LiveAccessPerson] | None | Unset):
            person (LiveAccessSubject | None | Unset):
            preview_comparison (LiveAccessComparison | None | Unset): Present when compared with an approved change.
            record (LiveAccessRecord | None | Unset):
            records (list[LiveAccessRecordLine] | None | Unset):
            records_on_hold (int | None | Unset): Records nobody opens until their access is worked out.
            rules_applying (int | None | Unset): Saved rules that have not reached every record and person yet.
            view (None | str | Unset): summary, person or record.
            warnings (list[LiveAccessWarning] | None | Unset):
    """

    cancelled: bool | None | Unset = UNSET
    groups: list[AccessRecordGroup] | None | Unset = UNSET
    kind: None | str | Unset = UNSET
    people: list[LiveAccessPerson] | None | Unset = UNSET
    person: LiveAccessSubject | None | Unset = UNSET
    preview_comparison: LiveAccessComparison | None | Unset = UNSET
    record: LiveAccessRecord | None | Unset = UNSET
    records: list[LiveAccessRecordLine] | None | Unset = UNSET
    records_on_hold: int | None | Unset = UNSET
    rules_applying: int | None | Unset = UNSET
    view: None | str | Unset = UNSET
    warnings: list[LiveAccessWarning] | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.live_access_comparison import LiveAccessComparison  # noqa: PLC0415
        from ..models.live_access_record import LiveAccessRecord  # noqa: PLC0415
        from ..models.live_access_subject import LiveAccessSubject  # noqa: PLC0415

        cancelled: bool | None | Unset
        if isinstance(self.cancelled, Unset):
            cancelled = UNSET
        else:
            cancelled = self.cancelled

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

        kind: None | str | Unset
        if isinstance(self.kind, Unset):
            kind = UNSET
        else:
            kind = self.kind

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

        person: dict[str, Any] | None | Unset
        if isinstance(self.person, Unset):
            person = UNSET
        elif isinstance(self.person, LiveAccessSubject):
            person = self.person.to_dict()
        else:
            person = self.person

        preview_comparison: dict[str, Any] | None | Unset
        if isinstance(self.preview_comparison, Unset):
            preview_comparison = UNSET
        elif isinstance(self.preview_comparison, LiveAccessComparison):
            preview_comparison = self.preview_comparison.to_dict()
        else:
            preview_comparison = self.preview_comparison

        record: dict[str, Any] | None | Unset
        if isinstance(self.record, Unset):
            record = UNSET
        elif isinstance(self.record, LiveAccessRecord):
            record = self.record.to_dict()
        else:
            record = self.record

        records: list[dict[str, Any]] | None | Unset
        if isinstance(self.records, Unset):
            records = UNSET
        elif isinstance(self.records, list):
            records = []
            for records_type_0_item_data in self.records:
                records_type_0_item = records_type_0_item_data.to_dict()
                records.append(records_type_0_item)

        else:
            records = self.records

        records_on_hold: int | None | Unset
        if isinstance(self.records_on_hold, Unset):
            records_on_hold = UNSET
        else:
            records_on_hold = self.records_on_hold

        rules_applying: int | None | Unset
        if isinstance(self.rules_applying, Unset):
            rules_applying = UNSET
        else:
            rules_applying = self.rules_applying

        view: None | str | Unset
        if isinstance(self.view, Unset):
            view = UNSET
        else:
            view = self.view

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
        if groups is not UNSET:
            field_dict["groups"] = groups
        if kind is not UNSET:
            field_dict["kind"] = kind
        if people is not UNSET:
            field_dict["people"] = people
        if person is not UNSET:
            field_dict["person"] = person
        if preview_comparison is not UNSET:
            field_dict["preview_comparison"] = preview_comparison
        if record is not UNSET:
            field_dict["record"] = record
        if records is not UNSET:
            field_dict["records"] = records
        if records_on_hold is not UNSET:
            field_dict["records_on_hold"] = records_on_hold
        if rules_applying is not UNSET:
            field_dict["rules_applying"] = rules_applying
        if view is not UNSET:
            field_dict["view"] = view
        if warnings is not UNSET:
            field_dict["warnings"] = warnings

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.access_record_group import AccessRecordGroup  # noqa: PLC0415
        from ..models.live_access_comparison import LiveAccessComparison  # noqa: PLC0415
        from ..models.live_access_person import LiveAccessPerson  # noqa: PLC0415
        from ..models.live_access_record import LiveAccessRecord  # noqa: PLC0415
        from ..models.live_access_record_line import LiveAccessRecordLine  # noqa: PLC0415
        from ..models.live_access_subject import LiveAccessSubject  # noqa: PLC0415
        from ..models.live_access_warning import LiveAccessWarning  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_cancelled(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        cancelled = _parse_cancelled(d.pop("cancelled", UNSET))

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

        def _parse_kind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        kind = _parse_kind(d.pop("kind", UNSET))

        def _parse_people(data: object) -> list[LiveAccessPerson] | None | Unset:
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
                    people_type_0_item = LiveAccessPerson.from_dict(people_type_0_item_data)

                    people_type_0.append(people_type_0_item)

                return people_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[LiveAccessPerson] | None | Unset, data)

        people = _parse_people(d.pop("people", UNSET))

        def _parse_person(data: object) -> LiveAccessSubject | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                person_type_0 = LiveAccessSubject.from_dict(data)

                return person_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(LiveAccessSubject | None | Unset, data)

        person = _parse_person(d.pop("person", UNSET))

        def _parse_preview_comparison(data: object) -> LiveAccessComparison | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                preview_comparison_type_0 = LiveAccessComparison.from_dict(data)

                return preview_comparison_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(LiveAccessComparison | None | Unset, data)

        preview_comparison = _parse_preview_comparison(d.pop("preview_comparison", UNSET))

        def _parse_record(data: object) -> LiveAccessRecord | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                record_type_0 = LiveAccessRecord.from_dict(data)

                return record_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(LiveAccessRecord | None | Unset, data)

        record = _parse_record(d.pop("record", UNSET))

        def _parse_records(data: object) -> list[LiveAccessRecordLine] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                records_type_0 = []
                _records_type_0 = data
                for records_type_0_item_data in _records_type_0:
                    records_type_0_item = LiveAccessRecordLine.from_dict(records_type_0_item_data)

                    records_type_0.append(records_type_0_item)

                return records_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[LiveAccessRecordLine] | None | Unset, data)

        records = _parse_records(d.pop("records", UNSET))

        def _parse_records_on_hold(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        records_on_hold = _parse_records_on_hold(d.pop("records_on_hold", UNSET))

        def _parse_rules_applying(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        rules_applying = _parse_rules_applying(d.pop("rules_applying", UNSET))

        def _parse_view(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        view = _parse_view(d.pop("view", UNSET))

        def _parse_warnings(data: object) -> list[LiveAccessWarning] | None | Unset:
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
                    warnings_type_0_item = LiveAccessWarning.from_dict(warnings_type_0_item_data)

                    warnings_type_0.append(warnings_type_0_item)

                return warnings_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[LiveAccessWarning] | None | Unset, data)

        warnings = _parse_warnings(d.pop("warnings", UNSET))

        live_access_result = cls(
            cancelled=cancelled,
            groups=groups,
            kind=kind,
            people=people,
            person=person,
            preview_comparison=preview_comparison,
            record=record,
            records=records,
            records_on_hold=records_on_hold,
            rules_applying=rules_applying,
            view=view,
            warnings=warnings,
        )

        live_access_result.additional_properties = d
        return live_access_result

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
