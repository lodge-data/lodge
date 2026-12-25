from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.model_run_create_run_kind import ModelRunCreateRunKind
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.model_input_binding import ModelInputBinding
    from ..models.model_run_create_parameters import ModelRunCreateParameters


T = TypeVar("T", bound="ModelRunCreate")


@_attrs_define
class ModelRunCreate:
    """
    Attributes:
        inputs (list[ModelInputBinding]):
        max_runtime_seconds (int):
        run_kind (ModelRunCreateRunKind):
        compute_profile_id (None | Unset | UUID):
        parameters (ModelRunCreateParameters | Unset):
        requested_instances (int | Unset):  Default: 1.
        source_draft_revision (int | None | Unset):
        source_model_version_id (None | Unset | UUID):
    """

    inputs: list[ModelInputBinding]
    max_runtime_seconds: int
    run_kind: ModelRunCreateRunKind
    compute_profile_id: None | Unset | UUID = UNSET
    parameters: ModelRunCreateParameters | Unset = UNSET
    requested_instances: int | Unset = 1
    source_draft_revision: int | None | Unset = UNSET
    source_model_version_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        inputs = []
        for inputs_item_data in self.inputs:
            inputs_item = inputs_item_data.to_dict()
            inputs.append(inputs_item)

        max_runtime_seconds = self.max_runtime_seconds

        run_kind = self.run_kind.value

        compute_profile_id: None | str | Unset
        if isinstance(self.compute_profile_id, Unset):
            compute_profile_id = UNSET
        elif isinstance(self.compute_profile_id, UUID):
            compute_profile_id = str(self.compute_profile_id)
        else:
            compute_profile_id = self.compute_profile_id

        parameters: dict[str, Any] | Unset = UNSET
        if not isinstance(self.parameters, Unset):
            parameters = self.parameters.to_dict()

        requested_instances = self.requested_instances

        source_draft_revision: int | None | Unset
        if isinstance(self.source_draft_revision, Unset):
            source_draft_revision = UNSET
        else:
            source_draft_revision = self.source_draft_revision

        source_model_version_id: None | str | Unset
        if isinstance(self.source_model_version_id, Unset):
            source_model_version_id = UNSET
        elif isinstance(self.source_model_version_id, UUID):
            source_model_version_id = str(self.source_model_version_id)
        else:
            source_model_version_id = self.source_model_version_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "inputs": inputs,
                "max_runtime_seconds": max_runtime_seconds,
                "run_kind": run_kind,
            }
        )
        if compute_profile_id is not UNSET:
            field_dict["compute_profile_id"] = compute_profile_id
        if parameters is not UNSET:
            field_dict["parameters"] = parameters
        if requested_instances is not UNSET:
            field_dict["requested_instances"] = requested_instances
        if source_draft_revision is not UNSET:
            field_dict["source_draft_revision"] = source_draft_revision
        if source_model_version_id is not UNSET:
            field_dict["source_model_version_id"] = source_model_version_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.model_input_binding import ModelInputBinding  # noqa: PLC0415
        from ..models.model_run_create_parameters import ModelRunCreateParameters  # noqa: PLC0415

        d = dict(src_dict)
        inputs = []
        _inputs = d.pop("inputs")
        for inputs_item_data in _inputs:
            inputs_item = ModelInputBinding.from_dict(inputs_item_data)

            inputs.append(inputs_item)

        max_runtime_seconds = d.pop("max_runtime_seconds")

        run_kind = ModelRunCreateRunKind(d.pop("run_kind"))

        def _parse_compute_profile_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                compute_profile_id_type_0 = UUID(data)

                return compute_profile_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        compute_profile_id = _parse_compute_profile_id(d.pop("compute_profile_id", UNSET))

        _parameters = d.pop("parameters", UNSET)
        parameters: ModelRunCreateParameters | Unset
        if isinstance(_parameters, Unset):
            parameters = UNSET
        else:
            parameters = ModelRunCreateParameters.from_dict(_parameters)

        requested_instances = d.pop("requested_instances", UNSET)

        def _parse_source_draft_revision(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        source_draft_revision = _parse_source_draft_revision(d.pop("source_draft_revision", UNSET))

        def _parse_source_model_version_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                source_model_version_id_type_0 = UUID(data)

                return source_model_version_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        source_model_version_id = _parse_source_model_version_id(d.pop("source_model_version_id", UNSET))

        model_run_create = cls(
            inputs=inputs,
            max_runtime_seconds=max_runtime_seconds,
            run_kind=run_kind,
            compute_profile_id=compute_profile_id,
            parameters=parameters,
            requested_instances=requested_instances,
            source_draft_revision=source_draft_revision,
            source_model_version_id=source_model_version_id,
        )

        model_run_create.additional_properties = d
        return model_run_create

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
