"""A Main property-index run only dirties its own mapping's cached facets."""

from __future__ import annotations

import pytest
from sqlmodel import Session, col, select

import backend.core.runtime.sessions as runtime_sessions
import backend.workers.runtime as worker_runtime
import backend.workers.tabular_property_index as property_index_worker
from backend.core.runtime import Claimed, claim_run
from backend.models.knowledge.ontology_property_facet_summary import (
    OntologyPropertyFacetSummary,
)
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology.projection.async_runs import (
    claim_materialization_run,
    enqueue_materialization_run,
)
from backend.modules.ontology.tabular_mapping.property_index_runs import PROPERTY_INDEX_RUN_KIND
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
    _patch_rows,
    _seed_ontology,
)
from backend.tests.support.branch_worker import branch_worker_scope
from backend.tests.support.database_roles import owner_role
from backend.workers.tabular_materialization import execute_materialization_run

pytestmark = pytest.mark.integration


class _Lease:
    def check(self) -> None:
        return None

    def prepare_terminalization(self) -> None:
        return None


def test_property_index_completion_dirties_only_its_own_mapped_properties(
    db_session: Session,
    session_factory,
    project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A mapping's property-index run writes only its own properties.

    Marking every cached facet row dirty on every routine property-index
    run would force a full chunked rescan of properties the run never
    touched -- on a wide project, hundreds of properties re-walked per
    mapping's ordinary reindex. Only the rows for THIS mapping's own
    property names (``mapping_config``'s ``property_mappings``) should
    flip dirty; an unrelated, already-complete, already-fresh row for a
    property this mapping does not write must stay untouched.
    """

    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["account"]
    )
    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "name", "label"),
        pk_columns=["account_id"],
        row_count=1,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="name",
        property_mappings=[{"property": "label", "column": "label", "type": "string"}],
    )
    _patch_rows(monkeypatch, {table.id: [{"account_id": "a-1", "name": "Acme", "label": "gold"}]})

    # Pre-existing, already-complete cache rows: one for the property this
    # mapping writes, one for a property nothing here touches.
    db_session.add_all(
        [
            OntologyPropertyFacetSummary(
                project_id=project.id,
                property_name="label",
                value_type="string",
                policy_scope=scope,
                complete=True,
                dirty=False,
                count=0,
            )
            for scope in ("public", "sensitive")
        ]
        + [
            OntologyPropertyFacetSummary(
                project_id=project.id,
                property_name="untouched_by_this_mapping",
                value_type="string",
                policy_scope=scope,
                complete=True,
                dirty=False,
                count=0,
            )
            for scope in ("public", "sensitive")
        ]
    )
    # Only the rebuild worker reads and writes the shared cache rows themselves.
    with owner_role(db_session):
        db_session.flush()
    db_session.commit()

    parent = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(runtime_sessions, "progress_session", session_factory)
    monkeypatch.setattr(property_index_worker, "progress_session", session_factory)
    dispatched_children: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(
        property_index_worker.run_tabular_property_index_actor,
        "send",
        lambda run_id, **kwargs: dispatched_children.append((run_id, kwargs)),
    )
    parent_claim = claim_materialization_run(db_session, run_id=parent.id)
    assert isinstance(parent_claim, Claimed)
    db_session.commit()
    execute_materialization_run(
        run_id=parent.id,
        lease=_Lease(),  # type: ignore[arg-type]
        lease_token=parent_claim.lease_token,
        include_inferred_relationships=False,
    )
    db_session.expire_all()
    completed = db_session.get(TabularOntologyMaterializationRun, parent.id)
    assert completed is not None and completed.status == "completed"

    child = db_session.exec(
        select(TabularOntologyPropertyIndexRun).where(
            col(TabularOntologyPropertyIndexRun.materialization_run_id) == completed.id
        )
    ).one()
    child_claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, child.id)
    assert isinstance(child_claim, Claimed)
    db_session.commit()
    with branch_worker_scope(db_session):
        property_index_worker.execute_property_index_run(
            run_id=child.id,
            lease=_Lease(),  # type: ignore[arg-type]
            lease_token=child_claim.lease_token,
        )
    db_session.expire_all()
    indexed = db_session.get(TabularOntologyPropertyIndexRun, child.id)
    assert indexed is not None and indexed.status == "completed"

    with owner_role(db_session):
        rows = {
            (row.property_name, row.policy_scope): row.dirty
            for row in db_session.exec(
                select(OntologyPropertyFacetSummary).where(
                    col(OntologyPropertyFacetSummary.project_id) == project.id
                )
            ).all()
        }
    assert rows[("label", "public")] is True
    assert rows[("label", "sensitive")] is True
    assert rows[("untouched_by_this_mapping", "public")] is False
    assert rows[("untouched_by_this_mapping", "sensitive")] is False
