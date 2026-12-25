from __future__ import annotations

import uuid
from unittest.mock import MagicMock

import pytest

from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.observation_bindings import (
    validate_observation_bindings,
)


def _table() -> DataTable:
    return DataTable(
        project_id=uuid.uuid4(),
        display_name="Physical observations",
        pg_table_name=f"test_observations_{uuid.uuid4().hex}",
        columns=[
            {"name": name, "type": "number"} for name in ("x", "y", "z", "width", "depth", "height")
        ]
        + [
            {"name": "frame_id", "type": "string"},
            {"name": "observed_at", "type": "datetime"},
        ],
    )


def _config(**dimensions: str) -> dict:
    return {
        "observation_bindings": {
            "spatial": {
                "frame_entity_id_column": "frame_id",
                "x_m_column": "x",
                "y_m_column": "y",
                "z_m_column": "z",
                "observed_at_column": "observed_at",
                **dimensions,
            }
        }
    }


def test_metric_geometry_columns_are_mapping_owned() -> None:
    bindings = validate_observation_bindings(
        MagicMock(),
        datatable=_table(),
        tenant_id=None,
        entity_type="observed_object",
        mapping_config=_config(
            width_m_column="width",
            depth_m_column="depth",
            height_m_column="height",
        ),
    )

    assert bindings.spatial is not None
    assert bindings.spatial.dimensions_columns == ("width", "depth", "height")


def test_partial_metric_geometry_mapping_is_rejected() -> None:
    with pytest.raises(MappingValidationError, match="supplied together"):
        validate_observation_bindings(
            MagicMock(),
            datatable=_table(),
            tenant_id=None,
            entity_type="observed_object",
            mapping_config=_config(width_m_column="width"),
        )
