from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.approve_rule_inputs import ApproveRuleInputs
    from ..models.create_dimension import CreateDimension
    from ..models.create_key import CreateKey
    from ..models.create_role import CreateRole
    from ..models.create_rule import CreateRule
    from ..models.delete_dimension import DeleteDimension
    from ..models.delete_key import DeleteKey
    from ..models.delete_role import DeleteRole
    from ..models.delete_rule import DeleteRule
    from ..models.remove_member import RemoveMember
    from ..models.rename_dimension import RenameDimension
    from ..models.rename_key import RenameKey
    from ..models.revoke_rule_inputs import RevokeRuleInputs
    from ..models.set_member_role import SetMemberRole
    from ..models.set_person_links import SetPersonLinks
    from ..models.update_role import UpdateRole
    from ..models.update_rule import UpdateRule


T = TypeVar("T", bound="ChangeSetDraft")


@_attrs_define
class ChangeSetDraft:
    """What an agent submits: a title a person reads, and the operations in order.

    Attributes:
        operations (list[ApproveRuleInputs | CreateDimension | CreateKey | CreateRole | CreateRule | DeleteDimension |
            DeleteKey | DeleteRole | DeleteRule | RemoveMember | RenameDimension | RenameKey | RevokeRuleInputs |
            SetMemberRole | SetPersonLinks | UpdateRole | UpdateRule]):
        title (str):
        idempotency_key (None | str | Unset):
        summary (str | Unset):  Default: ''.
    """

    operations: list[
        ApproveRuleInputs
        | CreateDimension
        | CreateKey
        | CreateRole
        | CreateRule
        | DeleteDimension
        | DeleteKey
        | DeleteRole
        | DeleteRule
        | RemoveMember
        | RenameDimension
        | RenameKey
        | RevokeRuleInputs
        | SetMemberRole
        | SetPersonLinks
        | UpdateRole
        | UpdateRule
    ]
    title: str
    idempotency_key: None | str | Unset = UNSET
    summary: str | Unset = ""

    def to_dict(self) -> dict[str, Any]:
        from ..models.approve_rule_inputs import ApproveRuleInputs  # noqa: PLC0415
        from ..models.create_dimension import CreateDimension  # noqa: PLC0415
        from ..models.create_key import CreateKey  # noqa: PLC0415
        from ..models.create_role import CreateRole  # noqa: PLC0415
        from ..models.create_rule import CreateRule  # noqa: PLC0415
        from ..models.delete_dimension import DeleteDimension  # noqa: PLC0415
        from ..models.delete_key import DeleteKey  # noqa: PLC0415
        from ..models.delete_role import DeleteRole  # noqa: PLC0415
        from ..models.delete_rule import DeleteRule  # noqa: PLC0415
        from ..models.remove_member import RemoveMember  # noqa: PLC0415
        from ..models.rename_dimension import RenameDimension  # noqa: PLC0415
        from ..models.rename_key import RenameKey  # noqa: PLC0415
        from ..models.set_member_role import SetMemberRole  # noqa: PLC0415
        from ..models.set_person_links import SetPersonLinks  # noqa: PLC0415
        from ..models.update_role import UpdateRole  # noqa: PLC0415
        from ..models.update_rule import UpdateRule  # noqa: PLC0415

        operations = []
        for operations_item_data in self.operations:
            operations_item: dict[str, Any]
            if isinstance(operations_item_data, CreateDimension):
                operations_item = operations_item_data.to_dict()
            elif isinstance(operations_item_data, RenameDimension):
                operations_item = operations_item_data.to_dict()
            elif isinstance(operations_item_data, DeleteDimension):
                operations_item = operations_item_data.to_dict()
            elif isinstance(operations_item_data, CreateKey):
                operations_item = operations_item_data.to_dict()
            elif isinstance(operations_item_data, RenameKey):
                operations_item = operations_item_data.to_dict()
            elif isinstance(operations_item_data, DeleteKey):
                operations_item = operations_item_data.to_dict()
            elif isinstance(operations_item_data, CreateRule):
                operations_item = operations_item_data.to_dict()
            elif isinstance(operations_item_data, UpdateRule):
                operations_item = operations_item_data.to_dict()
            elif isinstance(operations_item_data, DeleteRule):
                operations_item = operations_item_data.to_dict()
            elif isinstance(operations_item_data, CreateRole):
                operations_item = operations_item_data.to_dict()
            elif isinstance(operations_item_data, UpdateRole):
                operations_item = operations_item_data.to_dict()
            elif isinstance(operations_item_data, DeleteRole):
                operations_item = operations_item_data.to_dict()
            elif isinstance(operations_item_data, SetMemberRole):
                operations_item = operations_item_data.to_dict()
            elif isinstance(operations_item_data, RemoveMember):
                operations_item = operations_item_data.to_dict()
            elif isinstance(operations_item_data, SetPersonLinks):
                operations_item = operations_item_data.to_dict()
            elif isinstance(operations_item_data, ApproveRuleInputs):
                operations_item = operations_item_data.to_dict()
            else:
                operations_item = operations_item_data.to_dict()

            operations.append(operations_item)

        title = self.title

        idempotency_key: None | str | Unset
        if isinstance(self.idempotency_key, Unset):
            idempotency_key = UNSET
        else:
            idempotency_key = self.idempotency_key

        summary = self.summary

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "operations": operations,
                "title": title,
            }
        )
        if idempotency_key is not UNSET:
            field_dict["idempotency_key"] = idempotency_key
        if summary is not UNSET:
            field_dict["summary"] = summary

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.approve_rule_inputs import ApproveRuleInputs  # noqa: PLC0415
        from ..models.create_dimension import CreateDimension  # noqa: PLC0415
        from ..models.create_key import CreateKey  # noqa: PLC0415
        from ..models.create_role import CreateRole  # noqa: PLC0415
        from ..models.create_rule import CreateRule  # noqa: PLC0415
        from ..models.delete_dimension import DeleteDimension  # noqa: PLC0415
        from ..models.delete_key import DeleteKey  # noqa: PLC0415
        from ..models.delete_role import DeleteRole  # noqa: PLC0415
        from ..models.delete_rule import DeleteRule  # noqa: PLC0415
        from ..models.remove_member import RemoveMember  # noqa: PLC0415
        from ..models.rename_dimension import RenameDimension  # noqa: PLC0415
        from ..models.rename_key import RenameKey  # noqa: PLC0415
        from ..models.revoke_rule_inputs import RevokeRuleInputs  # noqa: PLC0415
        from ..models.set_member_role import SetMemberRole  # noqa: PLC0415
        from ..models.set_person_links import SetPersonLinks  # noqa: PLC0415
        from ..models.update_role import UpdateRole  # noqa: PLC0415
        from ..models.update_rule import UpdateRule  # noqa: PLC0415

        d = dict(src_dict)
        operations = []
        _operations = d.pop("operations")
        for operations_item_data in _operations:

            def _parse_operations_item(
                data: object,
            ) -> (
                ApproveRuleInputs
                | CreateDimension
                | CreateKey
                | CreateRole
                | CreateRule
                | DeleteDimension
                | DeleteKey
                | DeleteRole
                | DeleteRule
                | RemoveMember
                | RenameDimension
                | RenameKey
                | RevokeRuleInputs
                | SetMemberRole
                | SetPersonLinks
                | UpdateRole
                | UpdateRule
            ):
                try:
                    if not isinstance(data, dict):
                        raise TypeError()
                    if not isinstance(data, dict) or set(data) - {
                        "id",
                        "key",
                        "kind",
                        "name",
                        "op",
                    }:
                        raise TypeError("Unexpected fields in closed response")
                    if "id" in data:
                        field_value = data["id"]
                        if type(field_value) not in [str, type(None)]:
                            raise TypeError("Invalid response field type")
                    if "key" not in data:
                        raise TypeError("Missing required response field")
                    if "key" in data:
                        field_value = data["key"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "kind" in data:
                        field_value = data["kind"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "name" not in data:
                        raise TypeError("Missing required response field")
                    if "name" in data:
                        field_value = data["name"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "op" not in data:
                        raise TypeError("Missing required response field")
                    if "op" in data:
                        field_value = data["op"]
                        if type(field_value) is not str or field_value != "create_dimension":
                            raise ValueError("Response field does not match its literal")

                    operations_item_type_0 = CreateDimension.from_dict(data)

                    return operations_item_type_0
                except (TypeError, ValueError, AttributeError, KeyError):
                    pass
                try:
                    if not isinstance(data, dict):
                        raise TypeError()
                    if not isinstance(data, dict) or set(data) - {
                        "dimension_id",
                        "name",
                        "op",
                    }:
                        raise TypeError("Unexpected fields in closed response")
                    if "dimension_id" not in data:
                        raise TypeError("Missing required response field")
                    if "dimension_id" in data:
                        field_value = data["dimension_id"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "name" not in data:
                        raise TypeError("Missing required response field")
                    if "name" in data:
                        field_value = data["name"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "op" not in data:
                        raise TypeError("Missing required response field")
                    if "op" in data:
                        field_value = data["op"]
                        if type(field_value) is not str or field_value != "rename_dimension":
                            raise ValueError("Response field does not match its literal")

                    operations_item_type_1 = RenameDimension.from_dict(data)

                    return operations_item_type_1
                except (TypeError, ValueError, AttributeError, KeyError):
                    pass
                try:
                    if not isinstance(data, dict):
                        raise TypeError()
                    if not isinstance(data, dict) or set(data) - {
                        "dimension_id",
                        "op",
                    }:
                        raise TypeError("Unexpected fields in closed response")
                    if "dimension_id" not in data:
                        raise TypeError("Missing required response field")
                    if "dimension_id" in data:
                        field_value = data["dimension_id"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "op" not in data:
                        raise TypeError("Missing required response field")
                    if "op" in data:
                        field_value = data["op"]
                        if type(field_value) is not str or field_value != "delete_dimension":
                            raise ValueError("Response field does not match its literal")

                    operations_item_type_2 = DeleteDimension.from_dict(data)

                    return operations_item_type_2
                except (TypeError, ValueError, AttributeError, KeyError):
                    pass
                try:
                    if not isinstance(data, dict):
                        raise TypeError()
                    if not isinstance(data, dict) or set(data) - {
                        "dimension_id",
                        "id",
                        "name",
                        "op",
                        "sealed",
                        "value",
                    }:
                        raise TypeError("Unexpected fields in closed response")
                    if "dimension_id" not in data:
                        raise TypeError("Missing required response field")
                    if "dimension_id" in data:
                        field_value = data["dimension_id"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "id" in data:
                        field_value = data["id"]
                        if type(field_value) not in [str, type(None)]:
                            raise TypeError("Invalid response field type")
                    if "name" in data:
                        field_value = data["name"]
                        if type(field_value) not in [str, type(None)]:
                            raise TypeError("Invalid response field type")
                    if "op" not in data:
                        raise TypeError("Missing required response field")
                    if "op" in data:
                        field_value = data["op"]
                        if type(field_value) is not str or field_value != "create_key":
                            raise ValueError("Response field does not match its literal")
                    if "sealed" in data:
                        field_value = data["sealed"]
                        if type(field_value) not in [bool]:
                            raise TypeError("Invalid response field type")
                    if "value" not in data:
                        raise TypeError("Missing required response field")
                    if "value" in data:
                        field_value = data["value"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")

                    operations_item_type_3 = CreateKey.from_dict(data)

                    return operations_item_type_3
                except (TypeError, ValueError, AttributeError, KeyError):
                    pass
                try:
                    if not isinstance(data, dict):
                        raise TypeError()
                    if not isinstance(data, dict) or set(data) - {
                        "dimension_id",
                        "key_id",
                        "name",
                        "op",
                    }:
                        raise TypeError("Unexpected fields in closed response")
                    if "dimension_id" not in data:
                        raise TypeError("Missing required response field")
                    if "dimension_id" in data:
                        field_value = data["dimension_id"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "key_id" not in data:
                        raise TypeError("Missing required response field")
                    if "key_id" in data:
                        field_value = data["key_id"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "name" not in data:
                        raise TypeError("Missing required response field")
                    if "name" in data:
                        field_value = data["name"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "op" not in data:
                        raise TypeError("Missing required response field")
                    if "op" in data:
                        field_value = data["op"]
                        if type(field_value) is not str or field_value != "rename_key":
                            raise ValueError("Response field does not match its literal")

                    operations_item_type_4 = RenameKey.from_dict(data)

                    return operations_item_type_4
                except (TypeError, ValueError, AttributeError, KeyError):
                    pass
                try:
                    if not isinstance(data, dict):
                        raise TypeError()
                    if not isinstance(data, dict) or set(data) - {
                        "dimension_id",
                        "key_id",
                        "op",
                    }:
                        raise TypeError("Unexpected fields in closed response")
                    if "dimension_id" not in data:
                        raise TypeError("Missing required response field")
                    if "dimension_id" in data:
                        field_value = data["dimension_id"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "key_id" not in data:
                        raise TypeError("Missing required response field")
                    if "key_id" in data:
                        field_value = data["key_id"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "op" not in data:
                        raise TypeError("Missing required response field")
                    if "op" in data:
                        field_value = data["op"]
                        if type(field_value) is not str or field_value != "delete_key":
                            raise ValueError("Response field does not match its literal")

                    operations_item_type_5 = DeleteKey.from_dict(data)

                    return operations_item_type_5
                except (TypeError, ValueError, AttributeError, KeyError):
                    pass
                try:
                    if not isinstance(data, dict):
                        raise TypeError()
                    if not isinstance(data, dict) or set(data) - {
                        "definition",
                        "enabled",
                        "id",
                        "name",
                        "op",
                    }:
                        raise TypeError("Unexpected fields in closed response")
                    if "definition" not in data:
                        raise TypeError("Missing required response field")
                    if "definition" in data:
                        field_value = data["definition"]
                        if type(field_value) not in [dict]:
                            raise TypeError("Invalid response field type")
                    if "enabled" in data:
                        field_value = data["enabled"]
                        if type(field_value) not in [bool]:
                            raise TypeError("Invalid response field type")
                    if "id" in data:
                        field_value = data["id"]
                        if type(field_value) not in [str, type(None)]:
                            raise TypeError("Invalid response field type")
                    if "name" not in data:
                        raise TypeError("Missing required response field")
                    if "name" in data:
                        field_value = data["name"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "op" not in data:
                        raise TypeError("Missing required response field")
                    if "op" in data:
                        field_value = data["op"]
                        if type(field_value) is not str or field_value != "create_rule":
                            raise ValueError("Response field does not match its literal")

                    operations_item_type_6 = CreateRule.from_dict(data)

                    return operations_item_type_6
                except (TypeError, ValueError, AttributeError, KeyError):
                    pass
                try:
                    if not isinstance(data, dict):
                        raise TypeError()
                    if not isinstance(data, dict) or set(data) - {
                        "definition",
                        "enabled",
                        "expected_version",
                        "name",
                        "op",
                        "rule_id",
                    }:
                        raise TypeError("Unexpected fields in closed response")
                    if "definition" in data:
                        field_value = data["definition"]
                        if type(field_value) not in [dict, type(None)]:
                            raise TypeError("Invalid response field type")
                    if "enabled" in data:
                        field_value = data["enabled"]
                        if type(field_value) not in [bool, type(None)]:
                            raise TypeError("Invalid response field type")
                    if "expected_version" not in data:
                        raise TypeError("Missing required response field")
                    if "expected_version" in data:
                        field_value = data["expected_version"]
                        if type(field_value) not in [int]:
                            raise TypeError("Invalid response field type")
                    if "name" in data:
                        field_value = data["name"]
                        if type(field_value) not in [str, type(None)]:
                            raise TypeError("Invalid response field type")
                    if "op" not in data:
                        raise TypeError("Missing required response field")
                    if "op" in data:
                        field_value = data["op"]
                        if type(field_value) is not str or field_value != "update_rule":
                            raise ValueError("Response field does not match its literal")
                    if "rule_id" not in data:
                        raise TypeError("Missing required response field")
                    if "rule_id" in data:
                        field_value = data["rule_id"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")

                    operations_item_type_7 = UpdateRule.from_dict(data)

                    return operations_item_type_7
                except (TypeError, ValueError, AttributeError, KeyError):
                    pass
                try:
                    if not isinstance(data, dict):
                        raise TypeError()
                    if not isinstance(data, dict) or set(data) - {
                        "op",
                        "rule_id",
                    }:
                        raise TypeError("Unexpected fields in closed response")
                    if "op" not in data:
                        raise TypeError("Missing required response field")
                    if "op" in data:
                        field_value = data["op"]
                        if type(field_value) is not str or field_value != "delete_rule":
                            raise ValueError("Response field does not match its literal")
                    if "rule_id" not in data:
                        raise TypeError("Missing required response field")
                    if "rule_id" in data:
                        field_value = data["rule_id"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")

                    operations_item_type_8 = DeleteRule.from_dict(data)

                    return operations_item_type_8
                except (TypeError, ValueError, AttributeError, KeyError):
                    pass
                try:
                    if not isinstance(data, dict):
                        raise TypeError()
                    if not isinstance(data, dict) or set(data) - {
                        "capabilities",
                        "copy_from_role_id",
                        "description",
                        "id",
                        "key",
                        "name",
                        "op",
                    }:
                        raise TypeError("Unexpected fields in closed response")
                    if "capabilities" in data:
                        field_value = data["capabilities"]
                        if type(field_value) not in [list, type(None)]:
                            raise TypeError("Invalid response field type")
                    if "copy_from_role_id" in data:
                        field_value = data["copy_from_role_id"]
                        if type(field_value) not in [str, type(None)]:
                            raise TypeError("Invalid response field type")
                    if "description" in data:
                        field_value = data["description"]
                        if type(field_value) not in [str, type(None)]:
                            raise TypeError("Invalid response field type")
                    if "id" in data:
                        field_value = data["id"]
                        if type(field_value) not in [str, type(None)]:
                            raise TypeError("Invalid response field type")
                    if "key" not in data:
                        raise TypeError("Missing required response field")
                    if "key" in data:
                        field_value = data["key"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "name" not in data:
                        raise TypeError("Missing required response field")
                    if "name" in data:
                        field_value = data["name"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "op" not in data:
                        raise TypeError("Missing required response field")
                    if "op" in data:
                        field_value = data["op"]
                        if type(field_value) is not str or field_value != "create_role":
                            raise ValueError("Response field does not match its literal")

                    operations_item_type_9 = CreateRole.from_dict(data)

                    return operations_item_type_9
                except (TypeError, ValueError, AttributeError, KeyError):
                    pass
                try:
                    if not isinstance(data, dict):
                        raise TypeError()
                    if not isinstance(data, dict) or set(data) - {
                        "capabilities",
                        "description",
                        "name",
                        "op",
                        "role_id",
                    }:
                        raise TypeError("Unexpected fields in closed response")
                    if "capabilities" in data:
                        field_value = data["capabilities"]
                        if type(field_value) not in [list, type(None)]:
                            raise TypeError("Invalid response field type")
                    if "description" in data:
                        field_value = data["description"]
                        if type(field_value) not in [str, type(None)]:
                            raise TypeError("Invalid response field type")
                    if "name" in data:
                        field_value = data["name"]
                        if type(field_value) not in [str, type(None)]:
                            raise TypeError("Invalid response field type")
                    if "op" not in data:
                        raise TypeError("Missing required response field")
                    if "op" in data:
                        field_value = data["op"]
                        if type(field_value) is not str or field_value != "update_role":
                            raise ValueError("Response field does not match its literal")
                    if "role_id" not in data:
                        raise TypeError("Missing required response field")
                    if "role_id" in data:
                        field_value = data["role_id"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")

                    operations_item_type_10 = UpdateRole.from_dict(data)

                    return operations_item_type_10
                except (TypeError, ValueError, AttributeError, KeyError):
                    pass
                try:
                    if not isinstance(data, dict):
                        raise TypeError()
                    if not isinstance(data, dict) or set(data) - {
                        "op",
                        "role_id",
                    }:
                        raise TypeError("Unexpected fields in closed response")
                    if "op" not in data:
                        raise TypeError("Missing required response field")
                    if "op" in data:
                        field_value = data["op"]
                        if type(field_value) is not str or field_value != "delete_role":
                            raise ValueError("Response field does not match its literal")
                    if "role_id" not in data:
                        raise TypeError("Missing required response field")
                    if "role_id" in data:
                        field_value = data["role_id"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")

                    operations_item_type_11 = DeleteRole.from_dict(data)

                    return operations_item_type_11
                except (TypeError, ValueError, AttributeError, KeyError):
                    pass
                try:
                    if not isinstance(data, dict):
                        raise TypeError()
                    if not isinstance(data, dict) or set(data) - {
                        "op",
                        "role_id",
                        "user_id",
                    }:
                        raise TypeError("Unexpected fields in closed response")
                    if "op" not in data:
                        raise TypeError("Missing required response field")
                    if "op" in data:
                        field_value = data["op"]
                        if type(field_value) is not str or field_value != "set_member_role":
                            raise ValueError("Response field does not match its literal")
                    if "role_id" not in data:
                        raise TypeError("Missing required response field")
                    if "role_id" in data:
                        field_value = data["role_id"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "user_id" not in data:
                        raise TypeError("Missing required response field")
                    if "user_id" in data:
                        field_value = data["user_id"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")

                    operations_item_type_12 = SetMemberRole.from_dict(data)

                    return operations_item_type_12
                except (TypeError, ValueError, AttributeError, KeyError):
                    pass
                try:
                    if not isinstance(data, dict):
                        raise TypeError()
                    if not isinstance(data, dict) or set(data) - {
                        "op",
                        "user_id",
                    }:
                        raise TypeError("Unexpected fields in closed response")
                    if "op" not in data:
                        raise TypeError("Missing required response field")
                    if "op" in data:
                        field_value = data["op"]
                        if type(field_value) is not str or field_value != "remove_member":
                            raise ValueError("Response field does not match its literal")
                    if "user_id" not in data:
                        raise TypeError("Missing required response field")
                    if "user_id" in data:
                        field_value = data["user_id"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")

                    operations_item_type_13 = RemoveMember.from_dict(data)

                    return operations_item_type_13
                except (TypeError, ValueError, AttributeError, KeyError):
                    pass
                try:
                    if not isinstance(data, dict):
                        raise TypeError()
                    if not isinstance(data, dict) or set(data) - {
                        "entity_ids",
                        "op",
                        "principal_id",
                        "principal_kind",
                    }:
                        raise TypeError("Unexpected fields in closed response")
                    if "entity_ids" not in data:
                        raise TypeError("Missing required response field")
                    if "entity_ids" in data:
                        field_value = data["entity_ids"]
                        if type(field_value) not in [list]:
                            raise TypeError("Invalid response field type")
                    if "op" not in data:
                        raise TypeError("Missing required response field")
                    if "op" in data:
                        field_value = data["op"]
                        if type(field_value) is not str or field_value != "set_person_links":
                            raise ValueError("Response field does not match its literal")
                    if "principal_id" not in data:
                        raise TypeError("Missing required response field")
                    if "principal_id" in data:
                        field_value = data["principal_id"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "principal_kind" in data:
                        field_value = data["principal_kind"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")

                    operations_item_type_14 = SetPersonLinks.from_dict(data)

                    return operations_item_type_14
                except (TypeError, ValueError, AttributeError, KeyError):
                    pass
                try:
                    if not isinstance(data, dict):
                        raise TypeError()
                    if not isinstance(data, dict) or set(data) - {
                        "op",
                        "rule_id",
                    }:
                        raise TypeError("Unexpected fields in closed response")
                    if "op" not in data:
                        raise TypeError("Missing required response field")
                    if "op" in data:
                        field_value = data["op"]
                        if type(field_value) is not str or field_value != "approve_rule_inputs":
                            raise ValueError("Response field does not match its literal")
                    if "rule_id" not in data:
                        raise TypeError("Missing required response field")
                    if "rule_id" in data:
                        field_value = data["rule_id"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")

                    operations_item_type_15 = ApproveRuleInputs.from_dict(data)

                    return operations_item_type_15
                except (TypeError, ValueError, AttributeError, KeyError):
                    pass
                if not isinstance(data, dict):
                    raise TypeError()
                if not isinstance(data, dict) or set(data) - {
                    "approval_ids",
                    "op",
                    "rule_id",
                }:
                    raise TypeError("Unexpected fields in closed response")
                if "approval_ids" not in data:
                    raise TypeError("Missing required response field")
                if "approval_ids" in data:
                    field_value = data["approval_ids"]
                    if type(field_value) not in [list]:
                        raise TypeError("Invalid response field type")
                if "op" not in data:
                    raise TypeError("Missing required response field")
                if "op" in data:
                    field_value = data["op"]
                    if type(field_value) is not str or field_value != "revoke_rule_inputs":
                        raise ValueError("Response field does not match its literal")
                if "rule_id" not in data:
                    raise TypeError("Missing required response field")
                if "rule_id" in data:
                    field_value = data["rule_id"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")

                operations_item_type_16 = RevokeRuleInputs.from_dict(data)

                return operations_item_type_16

            operations_item = _parse_operations_item(operations_item_data)

            operations.append(operations_item)

        title = d.pop("title")

        def _parse_idempotency_key(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        idempotency_key = _parse_idempotency_key(d.pop("idempotency_key", UNSET))

        summary = d.pop("summary", UNSET)

        change_set_draft = cls(
            operations=operations,
            title=title,
            idempotency_key=idempotency_key,
            summary=summary,
        )

        return change_set_draft
