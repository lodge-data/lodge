"""TransformCreate validation tests."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from backend.models.transforms import (
    MAX_INPUTS,
    MAX_OPERATION_CONFIG_BYTES,
    MAX_SOURCE_CODE_BYTES,
    TransformCreate,
    TransformKind,
    TransformOperationKind,
)

pytestmark = pytest.mark.unit


class TestCreateValidation:
    def test_unknown_kind_rejected(self) -> None:
        with pytest.raises(ValidationError, match="kind must be one of"):
            TransformCreate(
                project_id=uuid.uuid4(),
                display_name="x",
                kind="ruby",
                source_code="puts 1",
            )

    def test_each_kind_accepted(self) -> None:
        for k in TransformKind:
            payload = TransformCreate(
                project_id=uuid.uuid4(),
                display_name="x",
                kind=k.value,
                operation_kind=TransformOperationKind.CODE.value,
                operation_config={},
                source_code="",
            )
            assert payload.kind == k.value

    def test_legacy_managed_kind_rejected(self) -> None:
        with pytest.raises(ValidationError, match="kind must be one of"):
            TransformCreate(
                project_id=uuid.uuid4(),
                display_name="x",
                kind="managed",
                operation_kind=TransformOperationKind.CODE.value,
                operation_config={},
                source_code="",
            )

    def test_python_source_requires_inputs_dict_signature(self) -> None:
        with pytest.raises(ValidationError, match="exact signature"):
            TransformCreate(
                project_id=uuid.uuid4(),
                display_name="join",
                kind=TransformKind.PYTHON.value,
                source_code=(
                    "def transform(contact_enrichment, firecrawl_search_results):\n"
                    "    return contact_enrichment\n"
                ),
            )

    def test_python_source_accepts_contract_signature(self) -> None:
        payload = TransformCreate(
            project_id=uuid.uuid4(),
            display_name="join",
            kind=TransformKind.PYTHON.value,
            source_code=(
                "def transform(inputs):\n"
                "    contact_enrichment = inputs['contact_enrichment']\n"
                "    return contact_enrichment\n"
            ),
        )

        assert payload.source_code.startswith("def transform(inputs):")

    def test_blank_python_source_allowed_for_draft_creation(self) -> None:
        payload = TransformCreate(
            project_id=uuid.uuid4(),
            display_name="draft",
            kind=TransformKind.PYTHON.value,
            source_code="",
        )

        assert payload.source_code == ""

    def test_legacy_operation_kinds_rejected(self) -> None:
        for legacy_operation in ("geocoding", "web_enrichment", "ai_agent", "network_mapping"):
            with pytest.raises(ValidationError, match="operation_kind must be one of"):
                TransformCreate(
                    project_id=uuid.uuid4(),
                    display_name="x",
                    kind="sql",
                    operation_kind=legacy_operation,
                    source_code="SELECT 1",
                )

    def test_unknown_operation_kind_rejected(self) -> None:
        with pytest.raises(ValidationError, match="operation_kind must be one of"):
            TransformCreate(
                project_id=uuid.uuid4(),
                display_name="x",
                kind="sql",
                operation_kind="bespoke_lookup",
                source_code="SELECT 1",
            )

    def test_oversize_operation_config_rejected(self) -> None:
        with pytest.raises(ValidationError, match="operation_config exceeds"):
            TransformCreate(
                project_id=uuid.uuid4(),
                display_name="x",
                kind="sql",
                source_code="SELECT 1",
                operation_config={"payload": "a" * (MAX_OPERATION_CONFIG_BYTES + 1)},
            )

    def test_empty_display_name_rejected(self) -> None:
        with pytest.raises(ValidationError):
            TransformCreate(
                project_id=uuid.uuid4(),
                display_name="   ",  # whitespace-only
                kind="sql",
                source_code="",
            )

    def test_oversize_source_code_rejected(self) -> None:
        # Build a payload one byte over the cap. The cap is
        # byte-counted (not char-counted) so a multibyte paste
        # can't bypass.
        huge = "a" * (MAX_SOURCE_CODE_BYTES + 1)
        with pytest.raises(ValidationError, match="exceeds"):
            TransformCreate(
                project_id=uuid.uuid4(),
                display_name="x",
                kind="sql",
                source_code=huge,
            )

    def test_direct_inputs_must_have_id(self) -> None:
        with pytest.raises(ValidationError, match="must carry an 'id' key"):
            TransformCreate(
                project_id=uuid.uuid4(),
                display_name="x",
                kind="sql",
                source_code="",
                inputs=[{"kind": "datatable"}],  # missing id
            )

    def test_query_inputs_do_not_require_static_asset_id(self) -> None:
        payload = TransformCreate(
            project_id=uuid.uuid4(),
            display_name="x",
            kind="python",
            source_code="",
            inputs=[
                {
                    "kind": "document",
                    "mode": "query",
                    "name": "documents",
                    "where": {
                        "connector_id": str(uuid.uuid4()),
                        "processing_status": "complete",
                    },
                }
            ],
        )

        assert payload.inputs[0]["name"] == "documents"
        assert "id" not in payload.inputs[0]

    def test_inputs_id_must_be_valid_uuid(self) -> None:
        with pytest.raises(ValidationError, match="valid UUID"):
            TransformCreate(
                project_id=uuid.uuid4(),
                display_name="x",
                kind="sql",
                source_code="",
                inputs=[{"kind": "datatable", "id": "not-a-uuid"}],
            )

    def test_inputs_cap_enforced(self) -> None:
        """Pin the DoS guard - an authenticated caller posting a
        well-formed but oversized inputs list must be rejected
        BEFORE the per-entry UUID-parse loop runs."""
        oversized = [{"kind": "datatable", "id": str(uuid.uuid4())} for _ in range(MAX_INPUTS + 1)]
        with pytest.raises(ValidationError, match="at most"):
            TransformCreate(
                project_id=uuid.uuid4(),
                display_name="x",
                kind="sql",
                source_code="",
                inputs=oversized,
            )

    def test_inputs_at_cap_accepted(self) -> None:
        """Boundary: exactly MAX_INPUTS entries must succeed -
        the cap is inclusive, not strict-less-than."""
        at_cap = [{"kind": "datatable", "id": str(uuid.uuid4())} for _ in range(MAX_INPUTS)]
        payload = TransformCreate(
            project_id=uuid.uuid4(),
            display_name="x",
            kind="sql",
            source_code="",
            inputs=at_cap,
        )
        assert len(payload.inputs) == MAX_INPUTS

    def test_description_normalization(self) -> None:
        payload = TransformCreate(
            project_id=uuid.uuid4(),
            display_name="x",
            kind="sql",
            source_code="",
            description="   ",  # whitespace becomes None
        )
        assert payload.description is None
