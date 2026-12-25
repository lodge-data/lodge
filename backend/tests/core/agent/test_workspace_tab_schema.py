"""Agent descriptions must not promise another project ontology."""

from backend.core.agent.workspace_tabs.open_schema import OPEN_WORKSPACE_TAB_SCHEMA


def test_ontology_tab_schema_describes_one_project_tool() -> None:
    schema = OPEN_WORKSPACE_TAB_SCHEMA
    assert "one Data Map and does not create an asset" in schema["description"]
    fields = schema["parameters"]["properties"]
    assert "project UUID" in fields["workspace_id"]["description"]
    assert "does not rename Data Map" in fields["label"]["description"]
