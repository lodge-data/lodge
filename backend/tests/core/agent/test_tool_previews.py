"""What the operator actually sees in an approval prompt.

A preview that exists but reads "update automation" fails the point of
the rail, so these assert on rendered content: the target is named, the
changed values are present without clipping or losing whitespace.

Previews depend only on ``tool_input``, so they are exercised as unbound
methods rather than by constructing tools that want a database.
"""

from backend.core.agent.artifact_materialization_tool import MaterializeArtifactTool
from backend.core.agent.materialize_tool import MaterializeOntologyRecordsTool
from backend.core.agent.ontology_correction_tool import CorrectOntologyRecordsTool
from backend.core.agent.permissions import READ, SESSION
from backend.core.agent.run_python.tool import RunPythonTool
from backend.core.agent.sql_exec.tool import ExecProjectSqlTool
from backend.core.agent.tool_previews import (
    control_preview,
    ontology_operation_control_preview,
    ontology_operation_preview,
    payload_details,
    render_value,
)

# --- shared renderers -------------------------------------------------


def test_long_values_preserve_all_text_and_whitespace() -> None:
    value = "  first\n" + "x" * 5_000 + "\nlast  "
    assert render_value(value) == value


def test_lists_and_mappings_include_every_value() -> None:
    assert render_value(list(range(20))) == "[" + ", ".join(map(str, range(20))) + "]"
    values = {f"field_{index}": index for index in range(20)}
    assert all(f"{key}={value}" in render_value(values) for key, value in values.items())


def test_nested_payloads_render_inline() -> None:
    assert render_value({"schedule": "0 * * * *"}) == "{schedule=0 * * * *}"


def test_details_drop_noise_and_keep_values() -> None:
    details = dict(
        payload_details(
            {
                "action": "patch_node",
                "node_key": "fetch",
                "sql": "SELECT 1",
                "empty": "",
                "missing": None,
            }
        )
    )
    assert details == {
        "node_key": "fetch",
        "sql": "SELECT 1",
        "empty": "(empty)",
        "missing": "(none)",
    }


# --- control family ---------------------------------------------------


def test_control_preview_names_target_and_change() -> None:
    preview = control_preview(
        {"action": "patch_node", "name": "nightly-sync", "schedule": "0 * * * *"},
        workspace_kind="automation",
        mutation_kind="automation_write",
    )
    assert preview is not None
    assert "nightly-sync" in preview.summary
    assert "patch node" in preview.summary
    assert ("schedule", "0 * * * *") in preview.details


def test_control_preview_skips_ungated_calls() -> None:
    for kind in (READ, SESSION):
        assert (
            control_preview({"action": "list"}, workspace_kind="automation", mutation_kind=kind)
            is None
        )


def test_control_preview_flags_irreversible_actions() -> None:
    preview = control_preview(
        {"action": "delete", "name": "nightly-sync"},
        workspace_kind="automation",
        mutation_kind="automation_write",
        irreversible_actions=("delete",),
    )
    assert preview is not None and preview.reversible is False


def test_ontology_operation_preview_explains_decision_and_evidence() -> None:
    preview = ontology_operation_preview(
        {
            "operation_type_id": "approve_replenishment",
            "target_entity_id": "priority-account",
            "parameters": {
                "dispatch_center": "Regional depot",
                "cases": 48,
                "visits": ["Account A", "Account B"],
            },
            "source_refs": [
                {"kind": "entity", "id": "priority-account", "locator": {"property": "media"}},
                {"kind": "file", "id": "display-photo"},
            ],
            "rationale": (
                "The account is out of stock and its competitor display is below shelf price, "
                "so replenish it and verify the affected displays."
            ),
        }
    )
    assert preview is not None
    assert "account is out of stock" in preview.summary
    details = dict(preview.details)
    assert details["Operation"] == "approve_replenishment"
    assert "Regional depot" in details["Parameters"]
    assert "Evidence 1" in details and "media" in details["Evidence 1"]


def test_ontology_operation_control_preview_uses_scoped_run_details() -> None:
    preview = ontology_operation_control_preview(
        {"action": "approve", "operation_run_id": "run-id"},
        run_details={
            "operation_type_id": "operation-id",
            "operation_display_name": "Add six corridor stops",
            "target_entity_id": "route-id",
            "target_display_name": "Route 12",
            "parameters": {"truck_stops": 3, "sales_visits": 3},
            "source_refs": [{"kind": "entity", "id": "shelf-gap"}],
        },
    )
    assert preview is not None
    assert preview.summary == (
        "Approve “Add six corridor stops” for Route 12 using the recorded route and evidence."
    )
    details = dict(preview.details)
    assert details["Operation"] == "Add six corridor stops"
    assert details["Target"] == "Route 12"
    assert "truck_stops=3" in details["Parameters"]


# --- exec_project_sql -------------------------------------------------


def test_plain_select_is_a_read_and_never_prompts() -> None:
    args = {"sql": "SELECT 1 FROM rosters"}
    assert ExecProjectSqlTool.mutation_kind(None, args) == READ  # type: ignore[arg-type]
    assert ExecProjectSqlTool.preview(None, args) is None  # type: ignore[arg-type]


def test_ctas_shows_the_statement_not_just_the_table() -> None:
    args = {"sql": "SELECT a, b\n  FROM rosters", "save_as": "rowing_2024"}
    preview = ExecProjectSqlTool.preview(None, args)  # type: ignore[arg-type]
    assert preview is not None
    assert "rowing_2024" in preview.summary
    statement = dict(preview.details)["statement"]
    assert statement == "SELECT a, b FROM rosters"


# --- run_python -------------------------------------------------------


def test_running_code_does_not_prompt() -> None:
    assert RunPythonTool.preview(None, {"action": "run", "code": "print(1)"}) is None  # type: ignore[arg-type]


def test_delivering_a_file_prompts_and_names_it() -> None:
    preview = RunPythonTool.preview(  # type: ignore[arg-type]
        None, {"action": "deliver_file", "path": "outputs/report.docx"}
    )
    assert preview is not None
    assert "report.docx" in preview.summary
    assert dict(preview.details)["file"] == "outputs/report.docx"


def test_delivery_distinguishes_revision_from_new_asset() -> None:
    revising = RunPythonTool.preview(None, {"action": "deliver_file", "path": "a.docx"})  # type: ignore[arg-type]
    fresh = RunPythonTool.preview(  # type: ignore[arg-type]
        None, {"action": "deliver_file", "path": "a.docx", "deliver_as_new": True}
    )
    assert revising is not None and fresh is not None
    assert "revise in place" in dict(revising.details)["mode"]
    assert dict(fresh.details)["mode"] == "new asset"


# --- ontology writes --------------------------------------------------


def test_materialize_preview_breaks_down_by_type() -> None:
    preview = MaterializeOntologyRecordsTool.preview(  # type: ignore[arg-type]
        None,
        {
            "entities": [
                {"type": "person", "name": "Sunniva Bell-Kerrin"},
                {"type": "person", "name": "Jane Doe"},
                {"type": "team", "name": "Brown Women's Crew"},
            ],
            "relationships": [
                {
                    "type": "rows_for",
                    "from_name": "Jane Doe",
                    "from_type": "person",
                    "to_name": "Brown Women's Crew",
                    "to_type": "team",
                }
            ],
        },
    )
    assert preview is not None
    assert "3 entities" in preview.summary and "1 relationship" in preview.summary
    details = dict(preview.details)
    assert details["entity types"] == "person x2, team x1"
    assert "Sunniva Bell-Kerrin" in details["first entities"]


def test_correction_preview_marks_merges_irreversible() -> None:
    merging = CorrectOntologyRecordsTool.preview(  # type: ignore[arg-type]
        None, {"entity_merges": [{"from_id": "a", "into_id": "b"}]}
    )
    patching = CorrectOntologyRecordsTool.preview(  # type: ignore[arg-type]
        None, {"profile_patches": [{"property_name": "hometown"}]}
    )
    assert merging is not None and merging.reversible is False
    assert "1 entity merge" in merging.summary
    # Patches are additive, so they stay reversible.
    assert patching is not None and patching.reversible is True


def test_artifact_preview_reports_payload_size() -> None:
    preview = MaterializeArtifactTool.preview(  # type: ignore[arg-type]
        None,
        {
            "filename": "roster.csv",
            "content_type": "text/csv",
            "content_base64": "A" * 4_000,
        },
    )
    assert preview is not None
    assert "roster.csv" in preview.summary
    assert "3,000 bytes" in dict(preview.details)["size"]
