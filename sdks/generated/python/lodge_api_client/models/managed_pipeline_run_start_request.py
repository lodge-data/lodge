from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.managed_pipeline_run_start_request_input_fingerprints import (
        ManagedPipelineRunStartRequestInputFingerprints,
    )


T = TypeVar("T", bound="ManagedPipelineRunStartRequest")


@_attrs_define
class ManagedPipelineRunStartRequest:
    """
    Attributes:
        include_downstream (bool | Unset):  Default: False.
        input_fingerprints (ManagedPipelineRunStartRequestInputFingerprints | Unset):
        reprocess_all_documents (bool | Unset): Give function nodes every document of their upstream connector, not only
            the ones its latest sync changed. Use after editing a function to backfill its output over the connector's
            history. Default: False.
        run_key (None | str | Unset):
        start_node_keys (list[str] | Unset):
        target_node_keys (list[str] | Unset):
        test_case_id (None | str | Unset):
        trigger_key (None | str | Unset):
    """

    include_downstream: bool | Unset = False
    input_fingerprints: ManagedPipelineRunStartRequestInputFingerprints | Unset = UNSET
    reprocess_all_documents: bool | Unset = False
    run_key: None | str | Unset = UNSET
    start_node_keys: list[str] | Unset = UNSET
    target_node_keys: list[str] | Unset = UNSET
    test_case_id: None | str | Unset = UNSET
    trigger_key: None | str | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        include_downstream = self.include_downstream

        input_fingerprints: dict[str, Any] | Unset = UNSET
        if not isinstance(self.input_fingerprints, Unset):
            input_fingerprints = self.input_fingerprints.to_dict()

        reprocess_all_documents = self.reprocess_all_documents

        run_key: None | str | Unset
        if isinstance(self.run_key, Unset):
            run_key = UNSET
        else:
            run_key = self.run_key

        start_node_keys: list[str] | Unset = UNSET
        if not isinstance(self.start_node_keys, Unset):
            start_node_keys = self.start_node_keys

        target_node_keys: list[str] | Unset = UNSET
        if not isinstance(self.target_node_keys, Unset):
            target_node_keys = self.target_node_keys

        test_case_id: None | str | Unset
        if isinstance(self.test_case_id, Unset):
            test_case_id = UNSET
        else:
            test_case_id = self.test_case_id

        trigger_key: None | str | Unset
        if isinstance(self.trigger_key, Unset):
            trigger_key = UNSET
        else:
            trigger_key = self.trigger_key

        field_dict: dict[str, Any] = {}

        field_dict.update({})
        if include_downstream is not UNSET:
            field_dict["include_downstream"] = include_downstream
        if input_fingerprints is not UNSET:
            field_dict["input_fingerprints"] = input_fingerprints
        if reprocess_all_documents is not UNSET:
            field_dict["reprocess_all_documents"] = reprocess_all_documents
        if run_key is not UNSET:
            field_dict["run_key"] = run_key
        if start_node_keys is not UNSET:
            field_dict["start_node_keys"] = start_node_keys
        if target_node_keys is not UNSET:
            field_dict["target_node_keys"] = target_node_keys
        if test_case_id is not UNSET:
            field_dict["test_case_id"] = test_case_id
        if trigger_key is not UNSET:
            field_dict["trigger_key"] = trigger_key

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.managed_pipeline_run_start_request_input_fingerprints import (
            ManagedPipelineRunStartRequestInputFingerprints,  # noqa: PLC0415
        )

        d = dict(src_dict)
        include_downstream = d.pop("include_downstream", UNSET)

        _input_fingerprints = d.pop("input_fingerprints", UNSET)
        input_fingerprints: ManagedPipelineRunStartRequestInputFingerprints | Unset
        if isinstance(_input_fingerprints, Unset):
            input_fingerprints = UNSET
        else:
            input_fingerprints = ManagedPipelineRunStartRequestInputFingerprints.from_dict(_input_fingerprints)

        reprocess_all_documents = d.pop("reprocess_all_documents", UNSET)

        def _parse_run_key(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        run_key = _parse_run_key(d.pop("run_key", UNSET))

        start_node_keys = cast(list[str], d.pop("start_node_keys", UNSET))

        target_node_keys = cast(list[str], d.pop("target_node_keys", UNSET))

        def _parse_test_case_id(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        test_case_id = _parse_test_case_id(d.pop("test_case_id", UNSET))

        def _parse_trigger_key(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        trigger_key = _parse_trigger_key(d.pop("trigger_key", UNSET))

        managed_pipeline_run_start_request = cls(
            include_downstream=include_downstream,
            input_fingerprints=input_fingerprints,
            reprocess_all_documents=reprocess_all_documents,
            run_key=run_key,
            start_node_keys=start_node_keys,
            target_node_keys=target_node_keys,
            test_case_id=test_case_id,
            trigger_key=trigger_key,
        )

        return managed_pipeline_run_start_request
