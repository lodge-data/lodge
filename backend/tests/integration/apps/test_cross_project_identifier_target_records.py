"""An identifier target in another project matches only for people who may read the record.

The worker reads without row-level security. A team the owner restricted must not
be matched by identifier for a run whose approver cannot see it, and is matched
for one whose approver holds its access tuple, exactly as for a target mapping.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import targets
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.tests.integration.apps.test_cross_project_link_endpoint_visibility import (
    db_session as db_session,
)
from backend.tests.integration.apps.test_cross_project_link_endpoint_visibility import (
    linked as linked,
)
from backend.tests.integration.tabular.test_cross_project_tabular_target_records import (
    _admin_seeing,
    _restrict_badgers,
)

pytestmark = pytest.mark.integration


def _claim_team_id(owner_engine, tenant_id, owner_id, team_id: uuid.UUID, namespace: str) -> None:
    with owner_engine.begin() as connection:
        namespace_id = connection.execute(
            text(
                "INSERT INTO identity_namespaces "
                "(id, tenant_id, name, display_name, value_kind, active, metadata_json, "
                "created_at, updated_at) VALUES (gen_random_uuid(), :tenant, :name, :name, "
                "'string', true, '{}'::jsonb, now(), now()) RETURNING id"
            ),
            {"tenant": tenant_id, "name": namespace},
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO entity_identifier_claims "
                "(id, tenant_id, project_id, entity_id, entity_type_name, namespace_id, "
                "namespace_name, raw_value, normalized_value, confidence, validation_status, "
                "created_at, updated_at) VALUES (gen_random_uuid(), :tenant, :project, :entity, "
                "'team', :namespace_id, :namespace, 't1', 't1', 1.0, 'valid', now(), now())"
            ),
            {
                "tenant": tenant_id,
                "project": owner_id,
                "entity": team_id,
                "namespace_id": namespace_id,
                "namespace": namespace,
            },
        )


def _resolve_by_identifier(owner_engine, project, owner_id, namespace, approver: uuid.UUID):
    relationship = {
        "relationship_type": "plays_for",
        "source_columns": ["team_id"],
        "target_entity_type": "team",
        "target_identifier_namespace": namespace,
        "target_project_id": str(owner_id),
    }
    with Session(owner_engine) as session:
        (only,) = targets._prepare_relationship_target_resolvers(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            validation=MappingValidation(
                entity_type="player",
                identity_columns=["player_id"],
                name_column=None,
                property_mappings=[],
                relationship_mappings=[relationship],
            ),
            rows=RowSource(count=1, factory=lambda: iter(()), columns_factory=None),
            run=SimpleNamespace(actor_id=None, source_transaction_id=None),
            source_mapping=SimpleNamespace(id=uuid.uuid4(), approved_by=approver),
        )
        lookup = only.direct_target_entities_by_identity
        lookup.prefetch({("t1",)})
        target = lookup.get(("t1",))
        return only, (target.id if target is not None else None)


def test_a_restricted_foreign_record_matches_by_identifier_only_for_people_who_may_read_it(
    db_session: Session,  # noqa: F811
    owner_engine,
    project,
    linked,  # noqa: F811
) -> None:
    namespace = f"team_ref_{uuid.uuid4().hex[:12]}"
    team_id, tuple_id = _restrict_badgers(owner_engine, project.tenant_id, linked.owner.id)
    _claim_team_id(owner_engine, project.tenant_id, linked.owner.id, team_id, namespace)
    holder = _admin_seeing(owner_engine, project.tenant_id, linked.owner.id, tuple_id)
    try:
        # The project owner administers both projects but holds no key to the team.
        blocked, blocked_target = _resolve_by_identifier(
            owner_engine, project, linked.owner.id, namespace, project.owner_id
        )
        seen, seen_target = _resolve_by_identifier(
            owner_engine, project, linked.owner.id, namespace, holder
        )
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM principal_visible_tuples WHERE principal_id = :person"),
                {"person": str(holder)},
            )
            connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": holder})
            connection.execute(
                text("DELETE FROM entity_identifier_claims WHERE namespace_name = :name"),
                {"name": namespace},
            )
            connection.execute(
                text("DELETE FROM identity_namespaces WHERE name = :name"), {"name": namespace}
            )

    assert blocked_target is None
    assert seen_target == team_id
    assert blocked.target_mapping is None
    assert blocked.foreign_unresolved_reason == seen.foreign_unresolved_reason
    assert seen.foreign_unresolved_reason == "target not resolved"
