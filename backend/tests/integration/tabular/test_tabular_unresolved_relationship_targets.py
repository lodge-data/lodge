"""A relationship target that cannot be resolved is reported, never a silent zero.

A source row naming an account the ontology does not have still materializes
its contact; only the edge is missing. The run records that reference in
``unresolved_target_count`` and samples it on the projection run, counting a
repeated or replayed reference once.
"""

# ruff: noqa: F403,F405

from __future__ import annotations

import backend.modules.ontology.tabular_mapping as tabular_mapping
import backend.modules.ontology.tabular_mapping.materialization.core as materialization_core
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table


def _latest_projection_run(db_session: Session, project: Project) -> OntologyProjectionRun:
    return db_session.scalars(
        select(OntologyProjectionRun)
        .where(col(OntologyProjectionRun.project_id) == project.id)
        .order_by(col(OntologyProjectionRun.started_at).desc())
        .limit(1)
    ).one()


@pytest.mark.parametrize("aggregation", ["row_per_entity", "aggregate_per_identity"])
@pytest.mark.parametrize("write_batch_size", [1, 1_000])
def test_missing_relationship_target_is_counted_once_and_sampled(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    aggregation: str,
    write_batch_size: int,
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["account", "contact"],
        relationship_types=[("works_at", "contact", "account")],
    )
    account_table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    account_mapping = _mapping(
        db_session,
        account_table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
    )
    contact_rows = [
        {"contact_id": "c-1", "account_id": "acct-1", "full_name": "Ada"},
        {"contact_id": "c-2", "account_id": "acct-404", "full_name": "Grace"},
    ]
    if aggregation == "aggregate_per_identity":
        # The same contact naming the same missing account twice is one
        # unresolved reference, even when the rows land in separate batches.
        contact_rows.append({"contact_id": "c-2", "account_id": "acct-404", "full_name": "Grace"})
    contact_table = _datatable(
        db_session,
        project,
        name="Contacts",
        columns=_columns("contact_id", "account_id", "full_name"),
        row_count=len(contact_rows),
    )
    contact_mapping = _mapping(
        db_session,
        contact_table,
        entity_type="contact",
        identity_columns=["contact_id"],
        name_column="full_name",
        relationship_mappings=[
            {
                "relationship_type": "works_at",
                "source_columns": ["account_id"],
                "target_mapping_id": str(account_mapping.id),
                "target_identity_columns": ["account_id"],
                "target_entity_type": "account",
            }
        ],
    )
    contact_mapping.mapping_config = {**contact_mapping.mapping_config, "aggregation": aggregation}
    db_session.add(contact_mapping)
    db_session.commit()
    monkeypatch.setattr(
        tabular_mapping,
        "open_row_stream",
        fake_arrow_open_row_stream_by_table(
            {
                account_table.id: [{"account_id": "acct-1", "account_name": "Acme"}],
                contact_table.id: contact_rows,
            }
        ),
    )
    monkeypatch.setattr(materialization_core, "DEFAULT_ROW_WRITE_BATCH_SIZE", write_batch_size)
    account_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=account_mapping,
        datatable=account_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert account_run.status == "completed", account_run.failures

    for _attempt in range(2):
        run = materialize_tabular_ontology_mapping(
            db_session,
            mapping=contact_mapping,
            datatable=contact_table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
        )
        db_session.commit()

        # The contacts themselves are fine; only one edge has nowhere to go.
        assert run.status == "completed", run.failures
        assert run.entity_count == 2
        assert run.relationship_count == 1
        assert run.unresolved_target_count == 1
        details = _latest_projection_run(db_session, project).stage_statuses[
            "deterministic_relationship_projection"
        ]["details"]
        assert details["unresolved_targets"] == 1
        assert details["unresolved_target_samples"][0] == {
            "relationship_type": "works_at",
            "target_identity": {"account_id": "acct-404"},
        }
