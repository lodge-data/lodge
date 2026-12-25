from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.linked_record import LinkedRecord
    from ..models.public_app_viewer_claims import PublicAppViewerClaims
    from ..models.public_app_viewer_tiles import PublicAppViewerTiles
    from ..models.viewer_dependent import ViewerDependent
    from ..models.viewer_guest import ViewerGuest
    from ..models.viewer_key import ViewerKey
    from ..models.viewer_linked_record import ViewerLinkedRecord
    from ..models.viewer_user import ViewerUser


T = TypeVar("T", bound="PublicAppViewer")


@_attrs_define
class PublicAppViewer:
    """The viewer of a published app, as the app may know them.

    Attributes:
        signed_in (bool):
        claims (PublicAppViewerClaims | Unset):
        dependents (list[ViewerDependent] | Unset):
        guest (None | Unset | ViewerGuest):
        keys (list[ViewerKey] | Unset):
        linked_record (None | Unset | ViewerLinkedRecord):
        linked_records (list[LinkedRecord] | Unset):
        source_project_ids (list[UUID] | Unset):
        subject (None | str | Unset):
        tiles (PublicAppViewerTiles | Unset):
        user (None | Unset | ViewerUser):
    """

    signed_in: bool
    claims: PublicAppViewerClaims | Unset = UNSET
    dependents: list[ViewerDependent] | Unset = UNSET
    guest: None | Unset | ViewerGuest = UNSET
    keys: list[ViewerKey] | Unset = UNSET
    linked_record: None | Unset | ViewerLinkedRecord = UNSET
    linked_records: list[LinkedRecord] | Unset = UNSET
    source_project_ids: list[UUID] | Unset = UNSET
    subject: None | str | Unset = UNSET
    tiles: PublicAppViewerTiles | Unset = UNSET
    user: None | Unset | ViewerUser = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.viewer_guest import ViewerGuest  # noqa: PLC0415
        from ..models.viewer_linked_record import ViewerLinkedRecord  # noqa: PLC0415
        from ..models.viewer_user import ViewerUser  # noqa: PLC0415

        signed_in = self.signed_in

        claims: dict[str, Any] | Unset = UNSET
        if not isinstance(self.claims, Unset):
            claims = self.claims.to_dict()

        dependents: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.dependents, Unset):
            dependents = []
            for dependents_item_data in self.dependents:
                dependents_item = dependents_item_data.to_dict()
                dependents.append(dependents_item)

        guest: dict[str, Any] | None | Unset
        if isinstance(self.guest, Unset):
            guest = UNSET
        elif isinstance(self.guest, ViewerGuest):
            guest = self.guest.to_dict()
        else:
            guest = self.guest

        keys: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.keys, Unset):
            keys = []
            for keys_item_data in self.keys:
                keys_item = keys_item_data.to_dict()
                keys.append(keys_item)

        linked_record: dict[str, Any] | None | Unset
        if isinstance(self.linked_record, Unset):
            linked_record = UNSET
        elif isinstance(self.linked_record, ViewerLinkedRecord):
            linked_record = self.linked_record.to_dict()
        else:
            linked_record = self.linked_record

        linked_records: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.linked_records, Unset):
            linked_records = []
            for linked_records_item_data in self.linked_records:
                linked_records_item = linked_records_item_data.to_dict()
                linked_records.append(linked_records_item)

        source_project_ids: list[str] | Unset = UNSET
        if not isinstance(self.source_project_ids, Unset):
            source_project_ids = []
            for source_project_ids_item_data in self.source_project_ids:
                source_project_ids_item = str(source_project_ids_item_data)
                source_project_ids.append(source_project_ids_item)

        subject: None | str | Unset
        if isinstance(self.subject, Unset):
            subject = UNSET
        else:
            subject = self.subject

        tiles: dict[str, Any] | Unset = UNSET
        if not isinstance(self.tiles, Unset):
            tiles = self.tiles.to_dict()

        user: dict[str, Any] | None | Unset
        if isinstance(self.user, Unset):
            user = UNSET
        elif isinstance(self.user, ViewerUser):
            user = self.user.to_dict()
        else:
            user = self.user

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "signed_in": signed_in,
            }
        )
        if claims is not UNSET:
            field_dict["claims"] = claims
        if dependents is not UNSET:
            field_dict["dependents"] = dependents
        if guest is not UNSET:
            field_dict["guest"] = guest
        if keys is not UNSET:
            field_dict["keys"] = keys
        if linked_record is not UNSET:
            field_dict["linked_record"] = linked_record
        if linked_records is not UNSET:
            field_dict["linked_records"] = linked_records
        if source_project_ids is not UNSET:
            field_dict["source_project_ids"] = source_project_ids
        if subject is not UNSET:
            field_dict["subject"] = subject
        if tiles is not UNSET:
            field_dict["tiles"] = tiles
        if user is not UNSET:
            field_dict["user"] = user

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.linked_record import LinkedRecord  # noqa: PLC0415
        from ..models.public_app_viewer_claims import PublicAppViewerClaims  # noqa: PLC0415
        from ..models.public_app_viewer_tiles import PublicAppViewerTiles  # noqa: PLC0415
        from ..models.viewer_dependent import ViewerDependent  # noqa: PLC0415
        from ..models.viewer_guest import ViewerGuest  # noqa: PLC0415
        from ..models.viewer_key import ViewerKey  # noqa: PLC0415
        from ..models.viewer_linked_record import ViewerLinkedRecord  # noqa: PLC0415
        from ..models.viewer_user import ViewerUser  # noqa: PLC0415

        d = dict(src_dict)
        signed_in = d.pop("signed_in")

        _claims = d.pop("claims", UNSET)
        claims: PublicAppViewerClaims | Unset
        if isinstance(_claims, Unset):
            claims = UNSET
        else:
            claims = PublicAppViewerClaims.from_dict(_claims)

        _dependents = d.pop("dependents", UNSET)
        dependents: list[ViewerDependent] | Unset = UNSET
        if _dependents is not UNSET:
            dependents = []
            for dependents_item_data in _dependents:
                dependents_item = ViewerDependent.from_dict(dependents_item_data)

                dependents.append(dependents_item)

        def _parse_guest(data: object) -> None | Unset | ViewerGuest:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                guest_type_0 = ViewerGuest.from_dict(data)

                return guest_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | ViewerGuest, data)

        guest = _parse_guest(d.pop("guest", UNSET))

        _keys = d.pop("keys", UNSET)
        keys: list[ViewerKey] | Unset = UNSET
        if _keys is not UNSET:
            keys = []
            for keys_item_data in _keys:
                keys_item = ViewerKey.from_dict(keys_item_data)

                keys.append(keys_item)

        def _parse_linked_record(data: object) -> None | Unset | ViewerLinkedRecord:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                linked_record_type_0 = ViewerLinkedRecord.from_dict(data)

                return linked_record_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | ViewerLinkedRecord, data)

        linked_record = _parse_linked_record(d.pop("linked_record", UNSET))

        _linked_records = d.pop("linked_records", UNSET)
        linked_records: list[LinkedRecord] | Unset = UNSET
        if _linked_records is not UNSET:
            linked_records = []
            for linked_records_item_data in _linked_records:
                linked_records_item = LinkedRecord.from_dict(linked_records_item_data)

                linked_records.append(linked_records_item)

        _source_project_ids = d.pop("source_project_ids", UNSET)
        source_project_ids: list[UUID] | Unset = UNSET
        if _source_project_ids is not UNSET:
            source_project_ids = []
            for source_project_ids_item_data in _source_project_ids:
                source_project_ids_item = UUID(source_project_ids_item_data)

                source_project_ids.append(source_project_ids_item)

        def _parse_subject(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        subject = _parse_subject(d.pop("subject", UNSET))

        _tiles = d.pop("tiles", UNSET)
        tiles: PublicAppViewerTiles | Unset
        if isinstance(_tiles, Unset):
            tiles = UNSET
        else:
            tiles = PublicAppViewerTiles.from_dict(_tiles)

        def _parse_user(data: object) -> None | Unset | ViewerUser:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                user_type_0 = ViewerUser.from_dict(data)

                return user_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | ViewerUser, data)

        user = _parse_user(d.pop("user", UNSET))

        public_app_viewer = cls(
            signed_in=signed_in,
            claims=claims,
            dependents=dependents,
            guest=guest,
            keys=keys,
            linked_record=linked_record,
            linked_records=linked_records,
            source_project_ids=source_project_ids,
            subject=subject,
            tiles=tiles,
            user=user,
        )

        public_app_viewer.additional_properties = d
        return public_app_viewer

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
