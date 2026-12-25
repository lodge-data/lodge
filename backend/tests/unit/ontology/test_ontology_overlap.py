"""Unit tests for generic ontology structural overlap detection and merge acknowledgement."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from backend.core.agent.ontology_workspace.control_definition_actions import (
    OntologyDefinitionActionsMixin,
)
from backend.core.agent.ontology_workspace.operation_type_actions import (
    OntologyOperationTypeActionsMixin,
)
from backend.modules.ontology.overlap import (
    operation_footprint_overlap,
    operation_write_footprint,
)
from backend.modules.project_branches.branch_overlap_checks import (
    OVERLAPPING_OPERATION_TYPES_CHECK,
    PARALLEL_RELATIONSHIP_TYPES_CHECK,
)
from backend.modules.project_branches.merge_readiness import acknowledge_branch_overlaps


def test_operation_footprint_detects_parallel_created_entity_and_relationship() -> None:
    existing = operation_write_footprint(
        {
            "effects": [
                {"kind": "create_entity", "entity_type": "interaction", "ref": "new_item"},
                {
                    "kind": "create_relationship",
                    "relationship_type": "interaction_with_org",
                    "from_ref": "new_item",
                    "to_ref": "target",
                },
            ]
        }
    )
    parallel_same_entity = operation_write_footprint(
        {
            "effects": [
                {"kind": "create_entity", "entity_type": "interaction", "ref": "x"},
                {
                    "kind": "create_relationship",
                    "relationship_type": "interaction_with_contact",
                    "from_ref": "x",
                    "to_ref": "target",
                },
            ]
        }
    )
    distinct_property_update = operation_write_footprint(
        {
            "effects": [
                {
                    "kind": "update_target_properties",
                    "properties": {"website": {"parameter": "website"}},
                }
            ]
        }
    )

    assert operation_footprint_overlap(parallel_same_entity, existing) == {
        "shared_created_entity_types": ["interaction"]
    }
    assert operation_footprint_overlap(distinct_property_update, existing) is None


def test_operation_footprint_detects_exact_same_property_mutation_only() -> None:
    a = operation_write_footprint(
        {"effects": [{"kind": "update_target_properties", "properties": {"stage": "active"}}]}
    )
    b = operation_write_footprint(
        {"effects": [{"kind": "update_target_properties", "properties": {"stage": "paused"}}]}
    )
    c = operation_write_footprint(
        {
            "effects": [
                {
                    "kind": "update_target_properties",
                    "properties": {"stage": "active", "website": "https://example.com"},
                }
            ]
        }
    )

    assert operation_footprint_overlap(a, b) == {"shared_updated_properties": ["stage"]}
    assert operation_footprint_overlap(a, c) is None


class _FakeOntologyTool(OntologyDefinitionActionsMixin, OntologyOperationTypeActionsMixin):
    def __init__(self, project_id: uuid.UUID) -> None:
        self._project_id = project_id
        self._user_id = uuid.uuid4()
        self._session = MagicMock()
        self._proj = SimpleNamespace(id=project_id, tenant_id=uuid.uuid4())

    @contextmanager
    def _session_factory(self):
        yield self._session

    def _require_admin_write(self, session):
        return self._proj

    def _require_write_access(self, session, **kwargs):
        return None

    def _project(self, session):
        return self._proj

    def _anchor_workspace(self, session, tool_input):
        return SimpleNamespace(id=uuid.uuid4())

    def _record_definition_generation(self, session, workspace, **kwargs):
        return 1


def test_agent_create_relationship_type_refuses_overlap_until_confirmed() -> None:
    tool = _FakeOntologyTool(uuid.uuid4())
    existing = [
        {
            "id": str(uuid.uuid4()),
            "name": "note_with_owner",
            "display_name": "Note with owner",
            "description": "Canonical link",
            "from_entity_type": "note",
            "to_entity_type": "person",
            "cross_project": True,
        }
    ]
    tool_input = {
        "name": "note_with_contact",
        "display_name": "Note with contact",
        "from_entity_type": "note",
        "to_entity_type": "person",
        "cardinality": "many_to_many",
    }
    with (
        patch(
            "backend.core.agent.ontology_workspace.control_definition_actions."
            "overlapping_relationship_types",
            return_value=existing,
        ),
        patch(
            "backend.core.agent.ontology_workspace.control_definition_actions."
            "create_relationship_type"
        ) as create_mock,
    ):
        refused = tool._create_relationship_type(tool_input)
        assert refused["code"] == "overlapping_relationship_type"
        assert refused["existing_relationship_types"] == existing
        create_mock.assert_not_called()

        now = datetime.now(timezone.utc)
        created_row = SimpleNamespace(
            id=uuid.uuid4(),
            project_id=tool._project_id,
            name="note_with_contact",
            display_name="Note with contact",
            description=None,
            from_entity_type="note",
            to_entity_type="person",
            from_type_project_id=None,
            to_type_project_id=None,
            cardinality="many_to_many",
            identifies_same_entity=False,
            properties=[],
            predicate_aliases=[],
            qualifier_discriminators=[],
            inference_enabled=False,
            inference_policy={},
            deprecated_at=None,
            created_by=None,
            created_at=now,
            updated_at=now,
        )
        create_mock.return_value = created_row
        allowed = tool._create_relationship_type({**tool_input, "allow_overlap": True})
        assert allowed["action"] == "create_relationship_type"
        assert allowed["existing_similar_relationship_types"] == existing
        create_mock.assert_called_once()


def test_agent_create_operation_type_refuses_overlap_until_confirmed() -> None:
    tool = _FakeOntologyTool(uuid.uuid4())
    existing = [
        {
            "id": str(uuid.uuid4()),
            "name": "record_interaction",
            "display_name": "Record interaction",
            "description": "Canonical op",
            "target_entity_type": "person",
            "shared_created_entity_types": ["interaction"],
        }
    ]
    tool_input = {
        "name": "log_contact_interaction",
        "display_name": "Log contact interaction",
        "target_entity_type": "person",
        "effect_schema": {
            "effects": [{"kind": "create_entity", "entity_type": "interaction", "ref": "i"}]
        },
    }
    with (
        patch(
            "backend.core.agent.ontology_workspace.operation_type_actions."
            "overlapping_operation_types",
            return_value=existing,
        ),
        patch(
            "backend.core.agent.ontology_workspace.operation_type_actions."
            "create_operation_type"
        ) as create_mock,
    ):
        refused = tool._create_operation_type(tool_input)
        assert refused["code"] == "overlapping_operation_type"
        assert refused["existing_operation_types"] == existing
        create_mock.assert_not_called()

        now = datetime.now(timezone.utc)
        created_row = SimpleNamespace(
            id=uuid.uuid4(),
            project_id=tool._project_id,
            name="log_contact_interaction",
            display_name="Log contact interaction",
            description=None,
            target_entity_type="person",
            parameter_schema={},
            allowed_source_states=[],
            resulting_state=None,
            approval_policy={},
            side_effect_kind="none",
            execution_adapter="noop",
            adapter_config={},
            effect_schema=tool_input["effect_schema"],
            status="active",
            created_by=None,
            created_at=now,
            updated_at=now,
        )
        create_mock.return_value = created_row
        allowed = tool._create_operation_type({**tool_input, "allow_overlap": True})
        assert allowed["action"] == "create_operation_type"
        assert allowed["existing_similar_operation_types"] == existing
        create_mock.assert_called_once()


def test_acknowledge_branch_overlaps_flips_only_overlap_checks() -> None:
    verdict = {
        "ready": False,
        "checks": [
            {"name": PARALLEL_RELATIONSHIP_TYPES_CHECK, "status": "failed", "detail": "Overlap"},
            {"name": OVERLAPPING_OPERATION_TYPES_CHECK, "status": "failed", "detail": "Op overlap"},
            {"name": "entity_provenance", "status": "passed", "detail": "OK"},
        ],
    }
    assert acknowledge_branch_overlaps(verdict, False)["ready"] is False
    acked = acknowledge_branch_overlaps(verdict, True)
    assert acked["ready"] is True
    assert all(c["status"] == "passed" for c in acked["checks"])
    assert acked["checks"][0]["acknowledged"] is True

    # A non-overlap failure still keeps ready=False even when overlaps are acknowledged.
    with_other_failure = {
        "ready": False,
        "checks": [
            {"name": PARALLEL_RELATIONSHIP_TYPES_CHECK, "status": "failed", "detail": "Overlap"},
            {"name": "entity_provenance", "status": "failed", "detail": "Missing"},
        ],
    }
    still_blocked = acknowledge_branch_overlaps(with_other_failure, True)
    assert still_blocked["ready"] is False
    assert still_blocked["checks"][0]["status"] == "passed"
    assert still_blocked["checks"][1]["status"] == "failed"
