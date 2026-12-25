from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.access_capability import AccessCapability
    from ..models.access_person_link import AccessPersonLink
    from ..models.access_setup_dimension import AccessSetupDimension
    from ..models.access_setup_member import AccessSetupMember
    from ..models.access_setup_project import AccessSetupProject
    from ..models.access_setup_role import AccessSetupRole
    from ..models.access_setup_rule import AccessSetupRule


T = TypeVar("T", bound="AccessSetup")


@_attrs_define
class AccessSetup:
    """A project's whole access setup. Its ids are the ones change operations accept.

    Attributes:
        capabilities (list[AccessCapability]):
        dimensions (list[AccessSetupDimension]):
        members (list[AccessSetupMember]):
        person_links (list[AccessPersonLink]):
        project (AccessSetupProject):
        roles (list[AccessSetupRole]):
        rules (list[AccessSetupRule]):
    """

    capabilities: list[AccessCapability]
    dimensions: list[AccessSetupDimension]
    members: list[AccessSetupMember]
    person_links: list[AccessPersonLink]
    project: AccessSetupProject
    roles: list[AccessSetupRole]
    rules: list[AccessSetupRule]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        capabilities = []
        for capabilities_item_data in self.capabilities:
            capabilities_item = capabilities_item_data.to_dict()
            capabilities.append(capabilities_item)

        dimensions = []
        for dimensions_item_data in self.dimensions:
            dimensions_item = dimensions_item_data.to_dict()
            dimensions.append(dimensions_item)

        members = []
        for members_item_data in self.members:
            members_item = members_item_data.to_dict()
            members.append(members_item)

        person_links = []
        for person_links_item_data in self.person_links:
            person_links_item = person_links_item_data.to_dict()
            person_links.append(person_links_item)

        project = self.project.to_dict()

        roles = []
        for roles_item_data in self.roles:
            roles_item = roles_item_data.to_dict()
            roles.append(roles_item)

        rules = []
        for rules_item_data in self.rules:
            rules_item = rules_item_data.to_dict()
            rules.append(rules_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "capabilities": capabilities,
                "dimensions": dimensions,
                "members": members,
                "person_links": person_links,
                "project": project,
                "roles": roles,
                "rules": rules,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.access_capability import AccessCapability  # noqa: PLC0415
        from ..models.access_person_link import AccessPersonLink  # noqa: PLC0415
        from ..models.access_setup_dimension import AccessSetupDimension  # noqa: PLC0415
        from ..models.access_setup_member import AccessSetupMember  # noqa: PLC0415
        from ..models.access_setup_project import AccessSetupProject  # noqa: PLC0415
        from ..models.access_setup_role import AccessSetupRole  # noqa: PLC0415
        from ..models.access_setup_rule import AccessSetupRule  # noqa: PLC0415

        d = dict(src_dict)
        capabilities = []
        _capabilities = d.pop("capabilities")
        for capabilities_item_data in _capabilities:
            capabilities_item = AccessCapability.from_dict(capabilities_item_data)

            capabilities.append(capabilities_item)

        dimensions = []
        _dimensions = d.pop("dimensions")
        for dimensions_item_data in _dimensions:
            dimensions_item = AccessSetupDimension.from_dict(dimensions_item_data)

            dimensions.append(dimensions_item)

        members = []
        _members = d.pop("members")
        for members_item_data in _members:
            members_item = AccessSetupMember.from_dict(members_item_data)

            members.append(members_item)

        person_links = []
        _person_links = d.pop("person_links")
        for person_links_item_data in _person_links:
            person_links_item = AccessPersonLink.from_dict(person_links_item_data)

            person_links.append(person_links_item)

        project = AccessSetupProject.from_dict(d.pop("project"))

        roles = []
        _roles = d.pop("roles")
        for roles_item_data in _roles:
            roles_item = AccessSetupRole.from_dict(roles_item_data)

            roles.append(roles_item)

        rules = []
        _rules = d.pop("rules")
        for rules_item_data in _rules:
            rules_item = AccessSetupRule.from_dict(rules_item_data)

            rules.append(rules_item)

        access_setup = cls(
            capabilities=capabilities,
            dimensions=dimensions,
            members=members,
            person_links=person_links,
            project=project,
            roles=roles,
            rules=rules,
        )

        access_setup.additional_properties = d
        return access_setup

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
