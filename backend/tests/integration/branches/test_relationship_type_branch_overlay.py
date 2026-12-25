"""Branch edits shadow inherited relationship schemas without changing Main."""

import uuid

import pytest

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.operations.effect_validation import validate_effect_schema
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.relationship_types import (
    create_relationship_type,
    deprecate_relationship_type,
    get_relationship_type,
    list_relationship_types,
    update_relationship_type,
)

pytestmark = pytest.mark.integration


def test_relationship_type_overlay_preserves_logical_ids_and_main(db_session, project):
    logical = create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="season_assignment",
        display_name="Season assignment",
        from_entity_type="*",
        to_entity_type="*",
        cardinality="many_to_many",
        properties=[{"name": "season", "type": "number"}],
    )
    branches = [
        ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name=str(uuid.uuid4()))
        for _ in range(2)
    ]
    db_session.add_all(branches)
    db_session.flush()

    def listed(include_deprecated=False):
        return [
            row
            for row in list_relationship_types(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                include_deprecated=include_deprecated,
            )
            if row.name == logical.name
        ]

    def validate_action():
        validate_effect_schema(
            db_session,
            project=project,
            target_entity_type="person",
            effect_schema={
                "version": 1,
                "effects": [
                    {
                        "kind": "create_relationship",
                        "relationship_type": logical.name,
                        "from_ref": "target",
                        "to_ref": "target",
                    }
                ],
            },
        )

    with selected_branch_scope(branches[0].id):
        working = update_relationship_type(
            db_session, type_id=logical.id, qualifier_discriminators=["season"]
        )
        assert working.id != logical.id
        assert [row.id for row in listed()] == [working.id]
        assert get_relationship_type(db_session, logical.id).id == working.id
        assert get_relationship_type(db_session, working.id).id == working.id
        repeated = update_relationship_type(
            db_session, type_id=logical.id, display_name="Reported season assignment"
        )
        assert repeated.id == working.id
        assert repeated.qualifier_discriminators == ["season"]
        deprecate_relationship_type(db_session, logical.id)
        with pytest.raises(OperationValidationError, match="not active"):
            validate_action()
        assert listed() == []
        assert [row.id for row in listed(True)] == [working.id]
    for branch_id in (None, branches[1].id):
        with selected_branch_scope(branch_id):
            assert [row.id for row in listed()] == [logical.id]
            validate_action()
            original = get_relationship_type(db_session, logical.id)
            assert original.qualifier_discriminators == []
            assert original.display_name == "Season assignment"
            assert get_relationship_type(db_session, working.id) is None
