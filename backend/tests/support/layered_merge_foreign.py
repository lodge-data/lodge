"""Facts the fixture branch writes on the untouched Main entity ``keep``.

``add_foreign_facts`` adds, on top of ``build_layered_merge_fixture``, one case
per D1 promotion policy (``merge_layered_foreign``):

- a singleton (``entity_embeddings``, unique per entity and model): Main has
  ``main_keep_embedding``, the branch writes ``keep_embedding`` for the same
  model, which replaces it;
- evidence (``entity_identifier_claims``, ``ontology_property_provenance``):
  Main has ``main_keep_claim`` and ``main_keep_provenance``; the branch writes
  an identical copy of each that differs only in bookkeeping (run,
  transaction and materialization ids), which stays behind, and distinct
  evidence (``keep_claim_new``, ``keep_claim_other_source``,
  ``keep_provenance_new``), which is appended.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entity_embeddings import EMBEDDING_DIMENSION, EntityEmbedding
from backend.models.knowledge.identity_resolution_identity import EntityIdentifierClaim
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.tests.support.layered_merge_followup import named
from backend.tests.support.layered_merge_rows import LayeredMergeFixture

#: Branch rows D1 promotes, and the Main rows they replace, by fixture name.
PROMOTED = {
    "entity_embeddings": {"keep_embedding"},
    "entity_identifier_claims": {"keep_claim_new", "keep_claim_other_source"},
    "ontology_property_provenance": {"keep_provenance_new"},
}
REPLACED = {"entity_embeddings": {"main_keep_embedding"}}
#: Main's rows on ``keep`` after the merge, per table, by fixture name.
MAIN_ON_KEEP = {
    "entity_embeddings": {"keep_embedding"},
    "entity_identifier_claims": {"main_keep_claim", "keep_claim_new", "keep_claim_other_source"},
    "entity_profiles": {"keep_profile"},
    "ontology_property_provenance": {"main_keep_provenance", "keep_provenance_new"},
}
DUPLICATES = {
    "entity_identifier_claims": "keep_claim_same",
    "ontology_property_provenance": "keep_provenance_same",
}


def _claim(fixture: LayeredMergeFixture, keep: uuid.UUID, **values: Any) -> EntityIdentifierClaim:
    namespace = named(fixture, "namespace")
    return EntityIdentifierClaim(
        tenant_id=fixture.project.tenant_id,
        project_id=fixture.project.id,
        entity_id=keep,
        entity_type_name="player",
        namespace_id=namespace,
        namespace_name="layered_merge_fixture",
        source_asset_kind="datatable",
        validation_status="valid",
        **values,
    )


def _provenance(
    fixture: LayeredMergeFixture, keep: uuid.UUID, **values: Any
) -> OntologyPropertyProvenance:
    return OntologyPropertyProvenance(
        tenant_id=fixture.project.tenant_id,
        project_id=fixture.project.id,
        entity_id=keep,
        property_name="score",
        value_type="number",
        source_kind="datatable",
        source_id=named(fixture, "source_table"),
        output_locator={"property": "score"},
        emitter={"kind": "system"},
        **values,
    )


def _embedding(fixture: LayeredMergeFixture, keep: uuid.UUID, **values: Any) -> EntityEmbedding:
    return EntityEmbedding(
        tenant_id=fixture.project.tenant_id,
        project_id=fixture.project.id,
        entity_id=keep,
        entity_type_name="player",
        model_version="fixture-v1",
        **values,
    )


def add_foreign_facts(session: Session, fixture: LayeredMergeFixture, owner: uuid.UUID) -> None:
    """Main facts on ``keep`` and the branch's facts on it (see the module docstring)."""

    add, branch = fixture.add, fixture.branch.id
    keep, source = named(fixture, "keep"), named(fixture, "source_table")
    locator = {"row_key": "r1"}
    with selected_branch_scope(None):
        add(
            session,
            "main_keep_embedding",
            _embedding(fixture, keep, rendered_hash="main", embedding=[0.1] * EMBEDDING_DIMENSION),
        )
        add(
            session,
            "main_keep_claim",
            _claim(
                fixture,
                keep,
                raw_value="K-1",
                normalized_value="k-1",
                source_asset_id=source,
                source_locator={**locator, "source_transaction_id": "main-tx"},
                metadata_json={"source": "fixture"},
            ),
        )
        add(
            session,
            "main_keep_provenance",
            _provenance(fixture, keep, value_fingerprint="a" * 64, source_locator=locator),
        )
        session.commit()
    with selected_branch_scope(branch):
        labelled = {"project_branch_id": branch}
        add(
            session,
            "keep_embedding",
            _embedding(
                fixture,
                keep,
                rendered_hash="branch",
                embedding=[0.9] * EMBEDDING_DIMENSION,
                **labelled,
            ),
        )
        add(
            session,
            "keep_claim_same",
            _claim(
                fixture,
                keep,
                raw_value="K-1",
                normalized_value="k-1",
                source_asset_id=source,
                source_locator={**locator, "source_transaction_id": "branch-tx"},
                metadata_json={"source": "fixture", "orphaned_projection_run_id": "run-2"},
                **labelled,
            ),
        )
        add(
            session,
            "keep_claim_other_source",
            _claim(
                fixture,
                keep,
                raw_value="K-1",
                normalized_value="k-1",
                source_asset_id=uuid.uuid4(),
                source_locator=locator,
                metadata_json={"source": "fixture"},
                **labelled,
            ),
        )
        add(
            session,
            "keep_claim_new",
            _claim(
                fixture,
                keep,
                raw_value="K-2",
                normalized_value="k-2",
                source_asset_id=source,
                source_locator=locator,
                metadata_json={"source": "fixture"},
                **labelled,
            ),
        )
        add(
            session,
            "keep_provenance_same",
            _provenance(
                fixture,
                keep,
                value_fingerprint="a" * 64,
                source_locator={**locator, "transaction_id": "branch-tx"},
                **labelled,
            ),
        )
        add(
            session,
            "keep_provenance_new",
            _provenance(
                fixture, keep, value_fingerprint="b" * 64, source_locator=locator, **labelled
            ),
        )
        session.commit()
    session.commit()


def rows_on_keep(state: dict[str, Any]) -> dict[str, set[str]]:
    """Fixture names of the rows on ``keep`` in the ``MAIN_ON_KEEP`` tables of a state."""

    return {
        table: {row["id"] for row in state.get(table, []) if row.get("entity_id") == "keep"}
        for table in MAIN_ON_KEEP
    }


__all__ = [
    "DUPLICATES",
    "MAIN_ON_KEEP",
    "PROMOTED",
    "REPLACED",
    "add_foreign_facts",
    "rows_on_keep",
]
