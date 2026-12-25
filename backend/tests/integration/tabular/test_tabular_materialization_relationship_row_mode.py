"""Integration coverage for row-mode tabular relationship projection."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import func, text
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping.materialization.core as materialization_core
import backend.modules.ontology.tabular_mapping.materialization.existing_state as existing_state
from backend.api.admin_ontology.projection_runs.counts import counts_by_run
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.knowledge.tabular_relationship_assertions import (
    TabularRelationshipAssertion,
)
from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import EntityTabularContribution, TabularOntologyMapping
from backend.modules.ontology.projection.stamping import stamp_projection_run_counts
from backend.modules.ontology.read_models.service import relationship_graph_metadata_lookup
from backend.modules.ontology.relationship_contributions.service import (
    remove_relationship_contribution,
)
from backend.modules.ontology.relationship_contributions.tabular_assertions import (
    compact_evidence_rows,
    persist_tabular_relationship_assertion_values,
)
from backend.modules.ontology.tabular_mapping import (
    materialize_tabular_ontology_mapping,
    schema_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_relationships import (
    ExistingRelationshipCache,
    RelationshipKey,
)
from backend.tests.integration.tabular.relationship_row_mode_support import (
    _custom_mapping,
    verify_branch_ledger_replacement,
)
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _datatable,
    _patch_rows,
    _seed_entity_type,
)


def _seed_relationship_type(
    session: Session,
    project: Project,
    *,
    name: str,
    from_entity_type: str,
    to_entity_type: str,
) -> None:
    session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.replace("_", " ").title(),
            from_entity_type=from_entity_type,
            to_entity_type=to_entity_type,
            cardinality="many_to_one",
            properties=[],
        )
    )
    session.commit()


def _bundled_physical_state(
    session: Session, *, project: Project, mapping: TabularOntologyMapping
) -> dict[str, list[tuple[Any, ...]]]:
    """Physical output state for comparing content and current run attribution."""

    return {
        "entities": list(
            session.execute(
                text(
                    "SELECT id, ctid::text, updated_at, projection_run_id "
                    "FROM entities WHERE project_id=:project_id "
                    "AND entity_type='contact' ORDER BY id"
                ),
                {"project_id": project.id},
            ).tuples()
        ),
        "contributions": list(
            session.execute(
                text(
                    "SELECT id, ctid::text, created_at, updated_at, materialization_run_id, "
                    "projection_run_id FROM entity_tabular_contributions "
                    "WHERE mapping_id=:mapping_id ORDER BY id"
                ),
                {"mapping_id": mapping.id},
            ).tuples()
        ),
        "bundles": list(
            session.execute(
                text(
                    "SELECT bundle_id, ctid::text, created_at, updated_at, projection_run_id, "
                    "relationship_projection_run_id, relationship_ids, target_entity_ids, "
                    "evidence_ids, mapping_ordinals, valid_from_values, valid_to_values "
                    "FROM tabular_relationship_bundles WHERE mapping_id=:mapping_id "
                    "ORDER BY bundle_id"
                ),
                {"mapping_id": mapping.id},
            ).tuples()
        ),
    }


@pytest.mark.parametrize("ledger_mode", ["legacy", "dual", "compact", "bundled"])
def test_row_mode_relationship_projection_buffers_values_without_property_rows(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    ledger_mode: str,
) -> None:
    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", ledger_mode)
    monkeypatch.setattr(materialization_core, "DEFAULT_ROW_WRITE_BATCH_SIZE", 1)
    monkeypatch.setattr(existing_state, "LARGE_MATERIALIZATION_ROWS", 1)
    prefetched_keys: list[set[RelationshipKey]] = []
    original_prefetch = ExistingRelationshipCache.prefetch

    def tracked_prefetch(
        self: ExistingRelationshipCache,
        keys: Any,
    ) -> None:
        keys = set(keys)
        prefetched_keys.append(keys)
        original_prefetch(self, keys)

    monkeypatch.setattr(ExistingRelationshipCache, "prefetch", tracked_prefetch)
    _seed_entity_type(db_session, project, "account")
    _seed_entity_type(db_session, project, "contact")
    _seed_relationship_type(
        db_session,
        project,
        name="contact_at_account",
        from_entity_type="contact",
        to_entity_type="account",
    )
    account_table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=2,
    )
    contact_table = _datatable(
        db_session,
        project,
        name="Contacts",
        columns=_columns("contact_id", "account_id", "full_name"),
        pk_columns=["contact_id"],
        row_count=2,
    )
    account_mapping = _custom_mapping(
        db_session,
        account_table,
        {
            "entity_type": "account",
            "display_name": "Account",
            "identity_columns": ["account_id"],
            "name_column": "account_name",
            "property_mappings": [],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(account_table),
            "property_provenance_mode": "row",
        },
    )
    contact_mapping = _custom_mapping(
        db_session,
        contact_table,
        {
            "entity_type": "contact",
            "display_name": "Contact",
            "identity_columns": ["contact_id"],
            "name_column": "full_name",
            "property_mappings": [],
            "relationship_mappings": [
                {
                    "relationship_type": "contact_at_account",
                    "source_columns": ["account_id"],
                    "target_mapping_id": str(account_mapping.id),
                    "target_identity_columns": ["account_id"],
                    "target_entity_type": "account",
                }
            ],
            "schema_fingerprint": schema_fingerprint(contact_table),
            "property_provenance_mode": "row",
        },
    )
    _patch_rows(
        monkeypatch,
        {
            account_table.id: [
                {"account_id": "acct-1", "account_name": "Acme"},
                {"account_id": "acct-2", "account_name": "Beta"},
            ],
            contact_table.id: [
                {"contact_id": "contact-1", "account_id": "acct-1", "full_name": "Ada"},
                {"contact_id": "contact-2", "account_id": "acct-2", "full_name": "Grace"},
            ],
        },
    )

    account_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=account_mapping,
        datatable=account_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    if ledger_mode == "bundled":
        # Prove the production rollout transition, not only an empty-project
        # insert: the bundled rerun must replace prior physical edges without
        # leaving duplicate logical relationships.
        monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", "legacy")
    contact_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=contact_mapping,
        datatable=contact_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.flush()
    if ledger_mode == "bundled":
        assert db_session.scalar(select(func.count()).select_from(EntityRelationship)) == 2
        monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", "bundled")
        prefetched_keys.clear()
    prior_assertion_sources = {
        row.assertion_id: row.entity_tabular_contribution_id
        for row in db_session.scalars(select(TabularRelationshipAssertion)).all()
    }
    rerun = materialize_tabular_ontology_mapping(
        db_session,
        mapping=contact_mapping,
        datatable=contact_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    if ledger_mode == "bundled":
        physical_state = _bundled_physical_state(
            db_session, project=project, mapping=contact_mapping
        )
        unchanged_rerun = materialize_tabular_ontology_mapping(
            db_session,
            mapping=contact_mapping,
            datatable=contact_table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
        )
        db_session.commit()
        db_session.expire_all()
        assert unchanged_rerun.status == "completed", unchanged_rerun.failures
        current_state = _bundled_physical_state(
            db_session, project=project, mapping=contact_mapping
        )
        assert current_state["entities"] == physical_state["entities"]
        assert current_state["contributions"] == physical_state["contributions"]
        assert len(current_state["bundles"]) == len(physical_state["bundles"])
        current_projection_id = db_session.execute(
            text(
                "SELECT id FROM ontology_projection_runs "
                "WHERE metadata_json->>'tabular_materialization_run_id'=:run_id"
            ),
            {"run_id": str(unchanged_rerun.id)},
        ).scalar_one()
        for current, prior in zip(current_state["bundles"], physical_state["bundles"], strict=True):
            assert current[0] == prior[0]
            assert current[2] == prior[2]
            assert current[6:] == prior[6:]
            assert current[4:6] == (current_projection_id, current_projection_id)

    assert account_run.status == "completed"
    assert contact_run.status == "completed", contact_run.failures
    assert rerun.status == "completed", rerun.failures
    assert any(keys for keys in prefetched_keys) is (ledger_mode != "bundled")
    assert contact_run.relationship_count == 2
    assert db_session.scalar(select(func.count()).select_from(EntityRelationship)) == (
        0 if ledger_mode == "bundled" else 2
    )
    assert db_session.scalar(
        select(func.count()).select_from(OntologyRelationshipContribution)
    ) == (0 if ledger_mode in {"compact", "bundled"} else 2)
    assert db_session.scalar(select(func.count()).select_from(TabularRelationshipAssertion)) == (
        2 if ledger_mode in {"dual", "compact"} else 0
    )
    assert db_session.scalar(select(func.count()).select_from(TabularRelationshipBundle)) == (
        2 if ledger_mode == "bundled" else 0
    )
    current_assertion_sources = {
        row.assertion_id: row.entity_tabular_contribution_id
        for row in db_session.scalars(select(TabularRelationshipAssertion)).all()
    }
    if ledger_mode in {"legacy", "bundled"}:
        assert current_assertion_sources == {}
    elif ledger_mode in {"dual", "compact"}:
        assert current_assertion_sources.keys() == prior_assertion_sources.keys()
        # Assertion ids and their source entity contributions are stable
        # identities.  Reruns update the same source row in place; replacing
        # it would orphan evidence and create unnecessary WAL/index churn.
        assert current_assertion_sources == prior_assertion_sources
        assert db_session.scalars(
            select(EntityTabularContribution.id).where(
                col(EntityTabularContribution.id).in_(prior_assertion_sources.values())
            )
        ).all()
        assertion = db_session.scalars(select(TabularRelationshipAssertion).limit(1)).one()
        duplicate_value = {
            "branch_scope_id": assertion.branch_scope_id,
            "project_branch_id": assertion.project_branch_id,
            "assertion_id": assertion.assertion_id,
            "evidence_id": assertion.evidence_id,
            "contribution_key": assertion.contribution_key,
            "entity_tabular_contribution_id": assertion.entity_tabular_contribution_id,
            "relationship_id": assertion.relationship_id,
            "join_table_id": assertion.join_table_id,
            "source_columns": assertion.source_columns,
        }
        assert (
            persist_tabular_relationship_assertion_values(
                db_session,
                [duplicate_value, duplicate_value],
            )
            == 2
        )
        assert (
            db_session.scalar(select(func.count()).select_from(TabularRelationshipAssertion)) == 2
        )
    relationships = (
        [
            EntityRelationship.model_construct(**dict(row))
            for row in db_session.execute(
                text("SELECT * FROM ontology_relationship_edges")
            ).mappings()
        ]
        if ledger_mode == "bundled"
        else list(db_session.scalars(select(EntityRelationship)))
    )
    metadata = relationship_graph_metadata_lookup(db_session, relationships)
    assert {row["evidence_count"] for row in metadata.values()} == {1}
    assert {
        row["evidence"][0]["evidence_locator"]["cell"]["column"] for row in metadata.values()
    } == {"account_id"}
    if ledger_mode == "legacy":
        evidence_relationship_keys = {
            contribution.contribution_key
            for contribution in db_session.scalars(select(OntologyRelationshipContribution)).all()
        }
    elif ledger_mode in {"dual", "compact"}:
        compact_evidence = compact_evidence_rows(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            relationship_ids=[relationship.id for relationship in relationships],
        )
        evidence_relationship_keys = {
            row.relationship_properties["_tabular"]["relationship_key"] for row in compact_evidence
        }
    else:
        evidence_relationship_keys = set(
            db_session.scalars(
                text(
                    "SELECT contribution_key FROM ontology_relationship_evidence "
                    "WHERE project_id = :project_id"
                ),
                {"project_id": project.id},
            )
        )
    assert evidence_relationship_keys == {
        relationship.properties["_tabular"]["relationship_key"] for relationship in relationships
    }
    relationship_contributions = list(
        db_session.exec(
            select(EntityTabularContribution).where(
                col(EntityTabularContribution.mapping_id) == contact_mapping.id,
                col(EntityTabularContribution.relationship_id).is_not(None),
            )
        )
    )
    assert relationship_contributions == []
    entity_contributions = list(
        db_session.exec(
            select(EntityTabularContribution).where(
                col(EntityTabularContribution.mapping_id) == contact_mapping.id,
                col(EntityTabularContribution.entity_id).is_not(None),
            )
        )
    )
    assert {tuple(sorted(row.source_columns.items())) for row in entity_contributions} == {
        (("account_id", "acct-1"), ("contact_id", "contact-1"), ("full_name", "Ada")),
        (("account_id", "acct-2"), ("contact_id", "contact-2"), ("full_name", "Grace")),
    }
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(OntologyPropertyProvenance)
            .where(col(OntologyPropertyProvenance.mapping_id) == contact_mapping.id)
        )
        == 0
    )
    projection_run_ids = list(
        db_session.scalars(
            select(EntityTabularContribution.projection_run_id)
            .where(col(EntityTabularContribution.mapping_id) == contact_mapping.id)
            .where(col(EntityTabularContribution.projection_run_id).is_not(None))
            .distinct()
        )
    )
    assert len(projection_run_ids) == 1
    projection_run_id = projection_run_ids[0]
    assert projection_run_id is not None
    projection_run = db_session.get(OntologyProjectionRun, projection_run_id)
    assert projection_run is not None
    if ledger_mode == "legacy":
        # Legacy evidence rows are updated to the current relationship
        # projection run.  Entity-tabular source rows remain unchanged and
        # therefore still point at the prior entity projection run.
        relationship_projection_run_ids = {
            contribution.projection_run_id
            for contribution in db_session.scalars(select(OntologyRelationshipContribution)).all()
        }
        assert len(relationship_projection_run_ids) == 1
        relationship_projection_run_id = next(iter(relationship_projection_run_ids))
        assert relationship_projection_run_id != projection_run_id
        count_run_id = relationship_projection_run_id
    else:
        # Compact evidence is projected through the stable source-row
        # contribution, so counts remain owned by the entity projection run.
        count_run_id = projection_run_id
    assert count_run_id is not None
    assert counts_by_run(db_session, [count_run_id])[count_run_id].relationship_contributions == 2
    count_run = db_session.get(OntologyProjectionRun, count_run_id)
    assert count_run is not None
    stamp_projection_run_counts(db_session, count_run)
    assert count_run.relationship_contribution_count == 2
    # The per-run counter must agree with the logical evidence view in every
    # ledger mode; it exists only because the view cannot be counted per run
    # on a large ontology.
    assert count_run.relationship_contribution_count == db_session.scalar(
        text(
            "SELECT count(*) FROM ontology_relationship_evidence WHERE projection_run_id = :run_id"
        ),
        {"run_id": count_run_id},
    )
    if ledger_mode == "dual":
        generic_contribution = db_session.scalars(
            select(OntologyRelationshipContribution).limit(1)
        ).one()
        compact_assertion = db_session.scalars(
            select(TabularRelationshipAssertion).where(
                col(TabularRelationshipAssertion.contribution_key)
                == generic_contribution.contribution_key
            )
        ).one()
        assert compact_assertion.evidence_id == generic_contribution.id
        supported_relationship_id = generic_contribution.relationship_id
        assert supported_relationship_id is not None
        removed_relationship_id, relationship_deleted = remove_relationship_contribution(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            contribution_id=generic_contribution.id,
        )
        assert removed_relationship_id == supported_relationship_id
        assert relationship_deleted is False
        assert db_session.get(EntityRelationship, supported_relationship_id) is not None

    verify_branch_ledger_replacement(
        db_session, project, monkeypatch, account_table, contact_table, contact_mapping, ledger_mode
    )
