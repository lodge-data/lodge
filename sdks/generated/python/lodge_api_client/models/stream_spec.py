from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.field_spec import FieldSpec
    from ..models.relationship_spec import RelationshipSpec
    from ..models.selector_spec import SelectorSpec
    from ..models.state_spec import StateSpec


T = TypeVar("T", bound="StreamSpec")


@_attrs_define
class StreamSpec:
    """
    Attributes:
        display_name (str):
        entity_type (str):
        fields (list[FieldSpec]):
        identity (str):
        name (str):
        selectors (list[SelectorSpec]):
        color (None | str | Unset):
        defer_identity_to (list[str] | Unset):
        description (str | Unset):  Default: ''.
        extra_identities (list[str] | Unset):
        icon (None | str | Unset):
        name_template (None | str | Unset):
        relationships (list[RelationshipSpec] | Unset):
        state (None | StateSpec | Unset):
    """

    display_name: str
    entity_type: str
    fields: list[FieldSpec]
    identity: str
    name: str
    selectors: list[SelectorSpec]
    color: None | str | Unset = UNSET
    defer_identity_to: list[str] | Unset = UNSET
    description: str | Unset = ""
    extra_identities: list[str] | Unset = UNSET
    icon: None | str | Unset = UNSET
    name_template: None | str | Unset = UNSET
    relationships: list[RelationshipSpec] | Unset = UNSET
    state: None | StateSpec | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        from ..models.state_spec import StateSpec  # noqa: PLC0415

        display_name = self.display_name

        entity_type = self.entity_type

        fields = []
        for fields_item_data in self.fields:
            fields_item = fields_item_data.to_dict()
            fields.append(fields_item)

        identity = self.identity

        name = self.name

        selectors = []
        for selectors_item_data in self.selectors:
            selectors_item = selectors_item_data.to_dict()
            selectors.append(selectors_item)

        color: None | str | Unset
        if isinstance(self.color, Unset):
            color = UNSET
        else:
            color = self.color

        defer_identity_to: list[str] | Unset = UNSET
        if not isinstance(self.defer_identity_to, Unset):
            defer_identity_to = self.defer_identity_to

        description = self.description

        extra_identities: list[str] | Unset = UNSET
        if not isinstance(self.extra_identities, Unset):
            extra_identities = self.extra_identities

        icon: None | str | Unset
        if isinstance(self.icon, Unset):
            icon = UNSET
        else:
            icon = self.icon

        name_template: None | str | Unset
        if isinstance(self.name_template, Unset):
            name_template = UNSET
        else:
            name_template = self.name_template

        relationships: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.relationships, Unset):
            relationships = []
            for relationships_item_data in self.relationships:
                relationships_item = relationships_item_data.to_dict()
                relationships.append(relationships_item)

        state: dict[str, Any] | None | Unset
        if isinstance(self.state, Unset):
            state = UNSET
        elif isinstance(self.state, StateSpec):
            state = self.state.to_dict()
        else:
            state = self.state

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "display_name": display_name,
                "entity_type": entity_type,
                "fields": fields,
                "identity": identity,
                "name": name,
                "selectors": selectors,
            }
        )
        if color is not UNSET:
            field_dict["color"] = color
        if defer_identity_to is not UNSET:
            field_dict["defer_identity_to"] = defer_identity_to
        if description is not UNSET:
            field_dict["description"] = description
        if extra_identities is not UNSET:
            field_dict["extra_identities"] = extra_identities
        if icon is not UNSET:
            field_dict["icon"] = icon
        if name_template is not UNSET:
            field_dict["name_template"] = name_template
        if relationships is not UNSET:
            field_dict["relationships"] = relationships
        if state is not UNSET:
            field_dict["state"] = state

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.field_spec import FieldSpec  # noqa: PLC0415
        from ..models.relationship_spec import RelationshipSpec  # noqa: PLC0415
        from ..models.selector_spec import SelectorSpec  # noqa: PLC0415
        from ..models.state_spec import StateSpec  # noqa: PLC0415

        d = dict(src_dict)
        display_name = d.pop("display_name")

        entity_type = d.pop("entity_type")

        fields = []
        _fields = d.pop("fields")
        for fields_item_data in _fields:
            fields_item = FieldSpec.from_dict(fields_item_data)

            fields.append(fields_item)

        identity = d.pop("identity")

        name = d.pop("name")

        selectors = []
        _selectors = d.pop("selectors")
        for selectors_item_data in _selectors:
            selectors_item = SelectorSpec.from_dict(selectors_item_data)

            selectors.append(selectors_item)

        def _parse_color(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        color = _parse_color(d.pop("color", UNSET))

        defer_identity_to = cast(list[str], d.pop("defer_identity_to", UNSET))

        description = d.pop("description", UNSET)

        extra_identities = cast(list[str], d.pop("extra_identities", UNSET))

        def _parse_icon(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        icon = _parse_icon(d.pop("icon", UNSET))

        def _parse_name_template(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        name_template = _parse_name_template(d.pop("name_template", UNSET))

        _relationships = d.pop("relationships", UNSET)
        relationships: list[RelationshipSpec] | Unset = UNSET
        if _relationships is not UNSET:
            relationships = []
            for relationships_item_data in _relationships:
                relationships_item = RelationshipSpec.from_dict(relationships_item_data)

                relationships.append(relationships_item)

        def _parse_state(data: object) -> None | StateSpec | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                if not isinstance(data, dict) or set(data) - {
                    "context_fields",
                    "field",
                    "initial",
                    "map",
                    "states",
                }:
                    raise TypeError("Unexpected fields in closed response")
                if "context_fields" in data:
                    field_value = data["context_fields"]
                    if type(field_value) not in [list]:
                        raise TypeError("Invalid response field type")
                if "field" not in data:
                    raise TypeError("Missing required response field")
                if "field" in data:
                    field_value = data["field"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "initial" not in data:
                    raise TypeError("Missing required response field")
                if "initial" in data:
                    field_value = data["initial"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "map" not in data:
                    raise TypeError("Missing required response field")
                if "map" in data:
                    field_value = data["map"]
                    if type(field_value) not in [dict]:
                        raise TypeError("Invalid response field type")
                if "states" not in data:
                    raise TypeError("Missing required response field")
                if "states" in data:
                    field_value = data["states"]
                    if type(field_value) not in [list]:
                        raise TypeError("Invalid response field type")

                state_type_0 = StateSpec.from_dict(data)

                return state_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | StateSpec | Unset, data)

        state = _parse_state(d.pop("state", UNSET))

        stream_spec = cls(
            display_name=display_name,
            entity_type=entity_type,
            fields=fields,
            identity=identity,
            name=name,
            selectors=selectors,
            color=color,
            defer_identity_to=defer_identity_to,
            description=description,
            extra_identities=extra_identities,
            icon=icon,
            name_template=name_template,
            relationships=relationships,
            state=state,
        )

        return stream_spec
