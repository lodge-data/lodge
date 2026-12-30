"""Per-row relationship materialization for tabular ontology mappings."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import nullcontext
from typing import Any, cast

from sqlmodel import Session

from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import EntityTabularContribution, TabularOntologyMapping
from backend.modules.asset_locators import validated_datatable_row_locator
from backend.modules.asset_locators.datatable_builders import _ValidatedDatatableRowLocator
from backend.modules.ontology.projection.contract import (
    ProjectionEnvelope,
    generated_entity_projection_column_values,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
)
from backend.modules.ontology.relationship_contributions.service import (
    upsert_relationship_contribution,
)
from backend.modules.ontology.relationship_contributions.tabular_assertions import (
    tabular_assertion_id,
    tabular_relationship_assertion_value,
)
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _EntityEndpointRef,
    _ResolvedRelationshipMapping,
)
from backend.modules.ontology.tabular_mapping.materialization import relationship_contribution_cache
from backend.modules.ontology.tabular_mapping.materialization.deferred_self_relationships import (
    deferred_self_relationship_payload,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContribution,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_entities import (
    ExistingEntityCache,
)
from backend.modules.ontology.tabular_mapping.materialization.foreign_target_guard import (
    skips_archived_foreign_target,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.latest_relationship_rows import (
    EMPTY_SELECTION,
    LatestRowSelection,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_buffers import (
    PendingTabularRelationship,
    TabularRelationshipRef,
    append_relationship_contribution_insert_value,
    entity_tabular_relationship_contribution_value,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_match_window import (
    can_buffer_relationship_values,
    join_match_window,
    relationship_contribution_key,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_targets import (
    mapped_target,
    resolved_join_interval,
    resolved_mapping_is_self_referential,
    row_target_batches,
    unresolved_report,
)
from backend.modules.ontology.tabular_mapping.materialization.relationships import (
    _track_edge_mutation,
    _upsert_tabular_relationship,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.materialization.unresolved_targets import (
    resolve_unresolved_relationship_target,
)
from backend.modules.ontology.tabular_mapping.valid_time import relationship_edge_interval

_JOIN_DRAIN_ITEM_LIMIT = 10_000


def materialize_row_relationships(
    session: Session,
    *,
    row: dict[str, Any],
    row_index: int,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run_id: uuid.UUID,
    entity: Entity | _EntityEndpointRef,
    row_key: str,
    identities: dict[str, Any],
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    lineage_emitter: Any,
    existing: dict[str, ExistingContribution],
    existing_entities_by_id: ExistingEntityCache,
    entity_projection_envelope: ProjectionEnvelope,
    relationship_projection_envelope: ProjectionEnvelope,
    source_row: dict[str, Any],
    relationship_cache: dict[tuple[uuid.UUID, uuid.UUID, str], TabularRelationshipRef],
    relationship_contribution_ids: dict[str, uuid.UUID],
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
    entity_created: bool,
    entity_tabular_contribution_id: uuid.UUID,
    result: MaterializedRows,
    drain_batch: Callable[[MaterializedRows], None] | None = None,
    declare_new_self_targets: bool = True,
    latest_rows: LatestRowSelection = EMPTY_SELECTION,
) -> None:
    evidence_row_locator: _ValidatedDatatableRowLocator | None = None
    for mapping_ordinal, resolved_rel in enumerate(resolved_relationship_mappings):
        if not latest_rows.keeps(mapping_ordinal, row_index):
            continue
        rel = resolved_rel.relationship
        is_self_reference = resolved_mapping_is_self_referential(
            resolved_rel, mapping_id=mapping.id
        )
        is_join = resolved_rel.join_targets is not None
        target_batches = row_target_batches(resolved_rel, row=row, row_index=row_index)
        for target_batch in target_batches:
            cache_scope = (
                join_match_window(
                    relationship_cache=relationship_cache,
                    contribution_cache=relationship_contribution_ids,
                    result=result,
                    relationship=rel,
                    mapping_id=mapping.id,
                    row_key=row_key,
                    source_entity_id=entity.id,
                    source_created=entity_created,
                    target_ids=[
                        target.id for _identity, target, _interval in target_batch if target
                    ],
                )
                if is_join
                else nullcontext()
            )
            with cache_scope:
                for target_identity, target, join_interval in target_batch:
                    target_created = False
                    if target is None and is_self_reference:
                        target_key = _row_key(
                            mapped_target(resolved_rel).datatable_id, target_identity
                        )
                        target_ref = result.entity_ref(target_key)
                        target = target_ref.entity if target_ref is not None else None
                        # A caller whose source identities repeat across
                        # write windows prefetched these keys instead.
                        target_created = bool(
                            declare_new_self_targets
                            and target_ref is not None
                            and target_ref.is_new
                        )
                        if target is None and not any(
                            value in (None, "") for value in target_identity.values()
                        ):
                            result.defer_self_relationship(
                                mapping_ordinal=mapping_ordinal,
                                target_row_key=target_key,
                                payload=deferred_self_relationship_payload(
                                    rel=rel,
                                    validation=validation,
                                    source_row=source_row,
                                    target_identity=target_identity,
                                    entity_id=entity.id,
                                    row_key=row_key,
                                    identities=identities,
                                    entity_created=entity_created,
                                    entity_tabular_contribution_id=entity_tabular_contribution_id,
                                    join_interval=join_interval,
                                ),
                            )
                            continue
                    if target is None:
                        unresolved = resolve_unresolved_relationship_target(
                            session,
                            row=row,
                            mapping=mapping,
                            datatable=datatable,
                            run_id=run_id,
                            relationship=rel,
                            target_identity=target_identity,
                            tenant_id=tenant_id,
                            actor_id=actor_id,
                            lineage_emitter=lineage_emitter,
                            projection_envelope=entity_projection_envelope,
                            existing=existing,
                            existing_entities_by_id=existing_entities_by_id,
                            result=result,
                        )
                        if unresolved is None:
                            result.unresolved_targets.record(
                                row_key=row_key,
                                relationship_type=str(rel["relationship_type"]),
                                target_identity=target_identity,
                                **unresolved_report(resolved_rel, target_identity),
                            )
                            continue
                        target, target_created = unresolved
                    if skips_archived_foreign_target(
                        session,
                        project_id=mapping.project_id,
                        source_id=entity.id,
                        target=target,
                        relationship_type=str(rel["relationship_type"]),
                        relationship_cache=relationship_cache,
                    ):
                        result.unresolved_targets.record(
                            row_key=row_key,
                            relationship_type=str(rel["relationship_type"]),
                            target_identity=target_identity,
                            foreign_reason=resolved_rel.foreign_unresolved_reason,
                        )
                        continue
                    if evidence_row_locator is None:
                        evidence_row_locator = validated_datatable_row_locator(
                            row_key=row_key,
                            identity=identities,
                            transaction_id=datatable.live_transaction_id,
                        )
                    _materialize_relationship_edge(
                        session,
                        rel=rel,
                        target=target,
                        target_identity=target_identity,
                        row_key=row_key,
                        identities=identities,
                        evidence_row_locator=evidence_row_locator,
                        mapping=mapping,
                        datatable=datatable,
                        run_id=run_id,
                        entity=entity,
                        validation=validation,
                        relationship_projection_envelope=relationship_projection_envelope,
                        source_row=source_row,
                        relationship_cache=relationship_cache,
                        relationship_contribution_ids=relationship_contribution_ids,
                        entity_created=entity_created,
                        target_created=target_created,
                        entity_tabular_contribution_id=entity_tabular_contribution_id,
                        result=result,
                        join_interval=(
                            join_interval
                            if is_join
                            else resolved_join_interval(
                                resolved_rel,
                                row_index=row_index,
                                target_identity=target_identity,
                            )
                        ),
                    )
                if (
                    is_join
                    and drain_batch is not None
                    and result.pending_write_item_count() >= _JOIN_DRAIN_ITEM_LIMIT
                ):
                    drain_batch(result)


def _materialize_relationship_edge(
    session: Session,
    *,
    rel: dict[str, Any],
    target: Entity | _EntityEndpointRef,
    target_identity: dict[str, Any],
    row_key: str,
    identities: dict[str, Any],
    evidence_row_locator: _ValidatedDatatableRowLocator,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run_id: uuid.UUID,
    entity: Entity | _EntityEndpointRef,
    validation: MappingValidation,
    relationship_projection_envelope: ProjectionEnvelope,
    source_row: dict[str, Any],
    relationship_cache: dict[tuple[uuid.UUID, uuid.UUID, str], TabularRelationshipRef],
    relationship_contribution_ids: dict[str, uuid.UUID],
    entity_created: bool,
    entity_tabular_contribution_id: uuid.UUID,
    result: MaterializedRows,
    target_created: bool = False,
    join_interval: tuple[Any, Any] | None = None,
) -> None:
    relationship_key = relationship_contribution_key(
        relationship=rel,
        mapping_id=mapping.id,
        row_key=row_key,
        from_entity_id=entity.id,
        to_entity_id=target.id,
    )
    if isinstance(
        relationship_contribution_ids,
        relationship_contribution_cache.RelationshipContributionIdCache,
    ):
        if entity_created or target_created:
            relationship_contribution_ids.expect_new(relationship_key)
        else:
            # A no-op for every key the window prefetch loaded. A target an
            # earlier row of this window created could not be predicted: one
            # point lookup, instead of failing the whole run.
            relationship_contribution_ids.prefetch_additional((relationship_key,))
    assertion_id = tabular_assertion_id(relationship_key)
    result.observe_relationship_key(relationship_key, assertion_id)
    tabular_properties: dict[str, Any] = {
        "mapping_id": str(mapping.id),
        "datatable_id": str(datatable.id),
        "row_key": row_key,
        "relationship_key": relationship_key,
        "projector_key": TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
    }
    if rel.get("join_table_id"):
        tabular_properties["join_table_id"] = str(rel["join_table_id"])
    relationship_properties = {"_tabular": tabular_properties}
    # Join form: the resolver already unioned every matching join row's window.
    valid_from, valid_to = relationship_edge_interval(
        rel, validation, source_row, join_interval=join_interval
    )
    has_interval = (valid_from, valid_to) != (None, None)
    interval_key = (entity.id, target.id, rel["relationship_type"])
    widen_interval = has_interval and result.edge_interval_stamped(interval_key)
    if has_interval:
        result.stamp_edge_interval(interval_key)
    prior_outputs = result.prior_outputs
    if prior_outputs is not None:
        # A relationship refresh observes what is already there (so cleanup
        # keeps it) without rewriting it, and only ever adds to a stored edge.
        stored_edge = relationship_cache.get(interval_key)
        if stored_edge is not None and prior_outputs.relationship_present(
            edge=stored_edge,
            relationship_key=relationship_key,
            assertion_id=assertion_id,
            contribution_ids=relationship_contribution_ids,
        ):
            result.observe_relationship_id(stored_edge.id)
            return
        if stored_edge is not None and has_interval:
            widen_interval = True
    edge = _upsert_tabular_relationship(
        session,
        project_id=mapping.project_id,
        from_entity=entity,
        to_entity=target,
        relationship_type=rel["relationship_type"],
        properties=relationship_properties,
        valid_from=valid_from,
        valid_to=valid_to,
        widen_interval=widen_interval,
        projection_envelope=relationship_projection_envelope,
        relationship_cache=relationship_cache,
        skip_existing_lookup=entity_created or target_created,
        pending_new_relationships=result.pending_new_relationships,
        pending_new_relationship_edges=result.pending_new_relationship_edges,
        pending_new_relationship_values=result.pending_new_relationship_values
        if can_buffer_relationship_values(
            validation=validation,
            endpoint_created=entity_created or target_created,
            contribution_key=relationship_key,
            contribution_ids=relationship_contribution_ids,
        )
        else None,
    )
    if not isinstance(edge, PendingTabularRelationship) and prior_outputs is None:
        merged_edge_properties = {
            **(edge.properties or {}),
            **relationship_properties,
        }
        if edge.properties != merged_edge_properties:
            edge.properties = merged_edge_properties
            _track_edge_mutation(session, edge)
    result.observe_relationship_id(edge.id)
    result.pending_relationship_ids.add(edge.id)
    # The entity contribution already stores this complete source row once.
    # Keep only the relationship cells here instead of multiplying the same
    # wide JSON document by edge fanout. Target identity and the exact direct
    # or join evidence location are stored separately below.
    relationship_source_columns = {
        column: source_row.get(column) for column in rel["source_columns"] if column in source_row
    }
    evidence_locator = evidence_row_locator.for_columns(list(rel["source_columns"]))
    # Branch-native pending edges keep stable ids through set-based merge;
    # Main-derived working copies still need the compatibility ledger row.
    needs_tabular_relationship_contribution = (
        validation.property_provenance_mode == "property"
        or not is_main_owned(relationship_projection_envelope)
    )
    ledger_mode = result.relationship_ledger_mode
    use_compact_assertion = validation.property_provenance_mode == "row" and ledger_mode != "legacy"
    use_generic_contribution = (
        validation.property_provenance_mode == "property"
        or ledger_mode != "compact"
        or (
            not is_main_owned(relationship_projection_envelope)
            and not isinstance(edge, PendingTabularRelationship)
        )
    )
    evidence_id: uuid.UUID | None = None
    if isinstance(edge, PendingTabularRelationship):
        if use_generic_contribution:
            evidence_id = append_relationship_contribution_insert_value(
                pending_values=result.pending_relationship_contribution_values,
                project_id=mapping.project_id,
                relationship=edge,
                contribution_key=relationship_key,
                relationship_type=rel["relationship_type"],
                from_entity_id=entity.id,
                to_entity_id=target.id,
                relationship_properties=relationship_properties,
                evidence_locator=evidence_locator,
                evidence_locator_validated=True,
                projection_envelope=relationship_projection_envelope,
                existing_contribution_ids_by_key=relationship_contribution_ids,
            )
        if needs_tabular_relationship_contribution:
            result.pending_tabular_contribution_values.append(
                entity_tabular_relationship_contribution_value(
                    tenant_id=relationship_projection_envelope.tenant_id,
                    project_id=mapping.project_id,
                    datatable_id=datatable.id,
                    mapping_id=mapping.id,
                    materialization_run_id=run_id,
                    relationship_id=edge.id,
                    source_transaction_id=datatable.live_transaction_id,
                    row_key=row_key,
                    relationship_key=relationship_key,
                    source_columns=relationship_source_columns,
                    identity_values=target_identity,
                    projection_envelope=relationship_projection_envelope,
                )
            )
        relationship_contribution = None
    else:
        if use_generic_contribution:
            evidence_id = upsert_relationship_contribution(
                session,
                project_id=mapping.project_id,
                relationship=edge,
                contribution_key=relationship_key,
                relationship_type=rel["relationship_type"],
                from_entity_id=entity.id,
                to_entity_id=target.id,
                relationship_properties=relationship_properties,
                evidence_locator=evidence_locator,
                evidence_locator_validated=True,
                projection_envelope=relationship_projection_envelope,
                existing_contribution_ids_by_key=relationship_contribution_ids,
                pending_existing_updates=result.pending_relationship_contribution_updates,
                pending_existing_update_index=result.relationship_contribution_update_index,
                pending_new_contributions=result.pending_relationship_contributions,
                skip_existing_lookup=True,
                flush=False,
            ).id
        relationship_contribution = None
        if needs_tabular_relationship_contribution:
            relationship_contribution = EntityTabularContribution(
                tenant_id=relationship_projection_envelope.tenant_id,
                project_id=mapping.project_id,
                project_branch_id=relationship_projection_envelope.project_branch_id,
                datatable_id=datatable.id,
                mapping_id=mapping.id,
                materialization_run_id=run_id,
                relationship_id=edge.id,
                source_transaction_id=datatable.live_transaction_id,
                row_key=row_key,
                relationship_key=relationship_key,
                source_columns=relationship_source_columns,
                identity_values=target_identity,
                **generated_entity_projection_column_values(
                    relationship_projection_envelope,
                    relationship_id=edge.id,
                ),
            )
            result.pending_tabular_contributions.append(relationship_contribution)
    if use_compact_assertion:
        result.pending_tabular_relationship_assertion_values.append(
            tabular_relationship_assertion_value(
                project_branch_id=relationship_projection_envelope.project_branch_id,
                contribution_key=relationship_key,
                evidence_id=evidence_id,
                entity_tabular_contribution_id=entity_tabular_contribution_id,
                relationship_id=edge.id,
                source_columns=rel["source_columns"],
                join_table_id=(
                    uuid.UUID(str(rel["join_table_id"])) if rel.get("join_table_id") else None
                ),
            )
        )
    if validation.property_provenance_mode == "property":
        if relationship_contribution is None:
            raise RuntimeError("relationship provenance requires ORM relationship contribution")
        result.pending_relationship_property_provenance.append(
            (
                relationship_contribution,
                cast(EntityRelationship, edge),
                entity.id,
                rel["relationship_type"],
                list(rel["source_columns"]),
                row_key,
                identities,
            )
        )
