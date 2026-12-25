from __future__ import annotations

import uuid

from backend.core.connectors.sources.tabular_sync import _connector_physical_name_hint
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.security.sql_safety import build_data_table_name


def _physical_name(
    *,
    project_id: uuid.UUID,
    connector_id: uuid.UUID,
    branch_id: uuid.UUID | None,
) -> str:
    display_name = "official_womens_rowing_historical_roster_markdown"
    source_path = f"firecrawl:{display_name}"
    with selected_branch_scope(branch_id):
        hint = _connector_physical_name_hint(
            connector_id=str(connector_id),
            source_path=source_path,
            display_name=display_name,
        )
    return build_data_table_name(project_id, hint)


def test_connector_physical_name_preserves_identity_for_long_display_names() -> None:
    project_id = uuid.uuid4()
    first_connector_id = uuid.uuid4()
    second_connector_id = uuid.uuid4()

    first_name = _physical_name(
        project_id=project_id,
        connector_id=first_connector_id,
        branch_id=None,
    )
    repeated_name = _physical_name(
        project_id=project_id,
        connector_id=first_connector_id,
        branch_id=None,
    )
    second_connector_name = _physical_name(
        project_id=project_id,
        connector_id=second_connector_id,
        branch_id=None,
    )

    assert first_name == repeated_name
    assert first_name != second_connector_name


def test_connector_physical_name_isolated_by_project_branch() -> None:
    project_id = uuid.uuid4()
    connector_id = uuid.uuid4()

    main_name = _physical_name(
        project_id=project_id,
        connector_id=connector_id,
        branch_id=None,
    )
    branch_name = _physical_name(
        project_id=project_id,
        connector_id=connector_id,
        branch_id=uuid.uuid4(),
    )

    assert main_name != branch_name
