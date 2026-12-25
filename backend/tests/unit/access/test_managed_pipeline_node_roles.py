"""The role registry the runtimes and the test-mock layer share.

These are not tautologies against the runtime literals: the runtimes now
import these constants, so the value of the tests is pinning the DERIVED
behaviour -- config overrides, which types filter, and which do not --
that the mock role check depends on to predict hydration correctly.
"""

from __future__ import annotations

from backend.modules.managed_pipelines.node_roles import (
    ONTOLOGY_ENTITIES_ROLE,
    ONTOLOGY_OPERATION_RUNS_ROLE,
    consumed_roles,
    emitted_role,
    emitted_roles,
    propose_input_role,
)


def test_a_blank_configured_role_falls_back_to_the_default() -> None:
    assert propose_input_role({"upstream_output_role": "   "}) == ONTOLOGY_ENTITIES_ROLE
    assert propose_input_role({}) == ONTOLOGY_ENTITIES_ROLE


def test_record_query_role_matches_selected_record_kind() -> None:
    assert emitted_role("ontology_query", {}) == ONTOLOGY_ENTITIES_ROLE
    assert (
        emitted_role("ontology_query", {"record_kind": "actions"}) == ONTOLOGY_OPERATION_RUNS_ROLE
    )


def test_every_other_type_reads_every_role() -> None:
    """``None`` means unfiltered. The mock role check treats it as always
    satisfied, so getting this wrong would reject valid mocks."""
    for node_type in (
        "agent_run",
        "ontology_query",
        "geocode",
        "web_enrich",
        "notification",
        "external_webhook",
        "datatable_materialization",
        "property_writeback",
    ):
        assert consumed_roles(node_type, {}) is None


def test_an_agent_step_emits_only_the_role_it_configures() -> None:
    """Unconfigured agents resolve their role from the live typed contracts
    instead, so the registry must not invent one."""
    assert emitted_role("agent_run", {}) is None
    assert emitted_role("agent_run", {"row_output_role": "drafts"}) == "drafts"


def test_effect_only_steps_emit_no_role() -> None:
    assert emitted_role("notification", {}) is None
    assert emitted_role("external_webhook", {}) is None


def test_a_connector_step_reports_all_three_of_its_outputs() -> None:
    assert len(emitted_roles("connector_sync", {})) == 3


def test_types_that_emit_nothing_report_no_roles() -> None:
    assert emitted_roles("notification", {}) == ()
    assert emitted_roles("agent_run", {}) == ()
    assert emitted_roles("agent_run", {"row_output_role": "drafts"}) == ("drafts",)
