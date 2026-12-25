from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.project_read_role_type_0 import ProjectReadRoleType0
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.project_read_irb_metadata_type_0 import ProjectReadIrbMetadataType0


T = TypeVar("T", bound="ProjectRead")


@_attrs_define
class ProjectRead:
    """
    Attributes:
        description (None | str):
        id (UUID):
        name (str):
        owner_id (UUID):
        active_entity_graph_revision_id (None | Unset | UUID):
        effective_capabilities (list[str] | Unset):
        ferpa_protected (bool | Unset):  Default: False.
        irb_metadata (None | ProjectReadIrbMetadataType0 | Unset):
        role (None | ProjectReadRoleType0 | Unset):
        tenant_id (None | Unset | UUID):
    """

    description: None | str
    id: UUID
    name: str
    owner_id: UUID
    active_entity_graph_revision_id: None | Unset | UUID = UNSET
    effective_capabilities: list[str] | Unset = UNSET
    ferpa_protected: bool | Unset = False
    irb_metadata: None | ProjectReadIrbMetadataType0 | Unset = UNSET
    role: None | ProjectReadRoleType0 | Unset = UNSET
    tenant_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.project_read_irb_metadata_type_0 import ProjectReadIrbMetadataType0  # noqa: PLC0415

        description: None | str
        description = self.description

        id = str(self.id)

        name = self.name

        owner_id = str(self.owner_id)

        active_entity_graph_revision_id: None | str | Unset
        if isinstance(self.active_entity_graph_revision_id, Unset):
            active_entity_graph_revision_id = UNSET
        elif isinstance(self.active_entity_graph_revision_id, UUID):
            active_entity_graph_revision_id = str(self.active_entity_graph_revision_id)
        else:
            active_entity_graph_revision_id = self.active_entity_graph_revision_id

        effective_capabilities: list[str] | Unset = UNSET
        if not isinstance(self.effective_capabilities, Unset):
            effective_capabilities = self.effective_capabilities

        ferpa_protected = self.ferpa_protected

        irb_metadata: dict[str, Any] | None | Unset
        if isinstance(self.irb_metadata, Unset):
            irb_metadata = UNSET
        elif isinstance(self.irb_metadata, ProjectReadIrbMetadataType0):
            irb_metadata = self.irb_metadata.to_dict()
        else:
            irb_metadata = self.irb_metadata

        role: None | str | Unset
        if isinstance(self.role, Unset):
            role = UNSET
        elif isinstance(self.role, ProjectReadRoleType0):
            role = self.role.value
        else:
            role = self.role

        tenant_id: None | str | Unset
        if isinstance(self.tenant_id, Unset):
            tenant_id = UNSET
        elif isinstance(self.tenant_id, UUID):
            tenant_id = str(self.tenant_id)
        else:
            tenant_id = self.tenant_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "description": description,
                "id": id,
                "name": name,
                "owner_id": owner_id,
            }
        )
        if active_entity_graph_revision_id is not UNSET:
            field_dict["active_entity_graph_revision_id"] = active_entity_graph_revision_id
        if effective_capabilities is not UNSET:
            field_dict["effective_capabilities"] = effective_capabilities
        if ferpa_protected is not UNSET:
            field_dict["ferpa_protected"] = ferpa_protected
        if irb_metadata is not UNSET:
            field_dict["irb_metadata"] = irb_metadata
        if role is not UNSET:
            field_dict["role"] = role
        if tenant_id is not UNSET:
            field_dict["tenant_id"] = tenant_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.project_read_irb_metadata_type_0 import ProjectReadIrbMetadataType0  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        id = UUID(d.pop("id"))

        name = d.pop("name")

        owner_id = UUID(d.pop("owner_id"))

        def _parse_active_entity_graph_revision_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                active_entity_graph_revision_id_type_0 = UUID(data)

                return active_entity_graph_revision_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        active_entity_graph_revision_id = _parse_active_entity_graph_revision_id(
            d.pop("active_entity_graph_revision_id", UNSET)
        )

        effective_capabilities = cast(list[str], d.pop("effective_capabilities", UNSET))

        ferpa_protected = d.pop("ferpa_protected", UNSET)

        def _parse_irb_metadata(data: object) -> None | ProjectReadIrbMetadataType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                irb_metadata_type_0 = ProjectReadIrbMetadataType0.from_dict(data)

                return irb_metadata_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ProjectReadIrbMetadataType0 | Unset, data)

        irb_metadata = _parse_irb_metadata(d.pop("irb_metadata", UNSET))

        def _parse_role(data: object) -> None | ProjectReadRoleType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                role_type_0 = ProjectReadRoleType0(data)

                return role_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ProjectReadRoleType0 | Unset, data)

        role = _parse_role(d.pop("role", UNSET))

        def _parse_tenant_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                tenant_id_type_0 = UUID(data)

                return tenant_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        tenant_id = _parse_tenant_id(d.pop("tenant_id", UNSET))

        project_read = cls(
            description=description,
            id=id,
            name=name,
            owner_id=owner_id,
            active_entity_graph_revision_id=active_entity_graph_revision_id,
            effective_capabilities=effective_capabilities,
            ferpa_protected=ferpa_protected,
            irb_metadata=irb_metadata,
            role=role,
            tenant_id=tenant_id,
        )

        project_read.additional_properties = d
        return project_read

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
