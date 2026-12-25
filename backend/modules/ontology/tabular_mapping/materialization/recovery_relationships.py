"""Bounded checks of retained physical relationships and legacy source evidence."""

from dataclasses import dataclass
from uuid import UUID

from sqlmodel import col, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.core.ontology.provenance.properties import datatable_cell_source_locator
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_materialization_scratch import (
    TabularMaterializationRunEntity,
    TabularMaterializationRunKey,
)
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.projection.materialization_dependencies import (
    relationship_dependency_fingerprint,
)
from backend.modules.ontology.relationship_contributions.tabular_assertions import (
    tabular_assertion_id,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.recovery_checkpoint import (
    read_retained_binding_page,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_match_window import (
    relationship_contribution_key,
)


@dataclass(frozen=True)
class RetainedRelationshipPage:
    # Provenance and binding observations only. Source-backed interval validation,
    # later-run accounting and final revision fences remain required separately.
    rows: tuple[dict, ...]
    next_key: str
    complete: bool


def verify_retained_relationship_page(
    session,
    *,
    mapping,
    table,
    plan,
    resolved,
    projection_envelope,
    check_cancel,
    after_key="",
    page_size=128,
):
    if type(page_size) is not int or not 1 <= page_size <= 2000 or not callable(check_cancel):
        raise ValueError("Relationship verification requires a bounded cancellable page")
    check_cancel()
    if after_key and str(UUID(after_key)) != after_key:
        raise ValueError("Relationship cursor must be a canonical retained UUID")
    # Reuse the retained input/generation guard at its terminal cursor; this
    # performs no source scan and does not claim that the preceding rows passed.
    read_retained_binding_page(
        session,
        mapping=mapping,
        table=table,
        plan=plan,
        start_ordinal=plan["prepared_rows"],
        page_size=1,
        check_cancel=check_cancel,
    )
    if (
        relationship_dependency_fingerprint(session, mapping=mapping)
        != plan["relationship_dependencies"]
    ):
        raise ValueError("Relationship dependencies changed after recovery admission")
    envelope = projection_envelope
    if (
        (envelope.project_id, envelope.tenant_id, envelope.project_branch_id)
        != (mapping.project_id, mapping.tenant_id, mapping.project_branch_id)
        or envelope.source.asset_kind.value != "datatable"
        or envelope.source.asset_id != table.id
        or envelope.projector_id != f"tabular_relationship_join:{mapping.id}"
        or envelope.write_scope != envelope.projector_id
    ):
        raise ValueError("Recovery relationship projection is outside its mapping scope")
    for item in resolved:
        session.refresh(item.target_mapping, with_for_update={"read": True})
    by_type = _direct_targets(mapping, resolved)
    key = TabularMaterializationRunKey
    checkpoint, generation = UUID(plan["checkpoint_run_id"]), UUID(plan["scratch_generation"])
    keys = session.exec(
        select(key.key)
        .where(
            key.run_id == checkpoint,
            key.generation == generation,
            key.kind == "relationship_id",
            key.key > after_key,
        )
        .order_by(key.key)
        .limit(page_size)
    ).all()
    if not keys:
        return RetainedRelationshipPage((), after_key, True)
    ids = [UUID(value) for value in keys]
    observations, retained_keys = _verify_relationship_ids(
        session,
        mapping=mapping,
        table=table,
        ids=ids,
        by_type=by_type,
        envelope=envelope,
        check_cancel=check_cancel,
    )
    sources = {row["source"]["entity_id"]: row["source"] for row in observations}
    retained = session.exec(
        select(TabularMaterializationRunEntity)
        .where(
            TabularMaterializationRunEntity.run_id == checkpoint,
            TabularMaterializationRunEntity.generation == generation,
            col(TabularMaterializationRunEntity.entity_id).in_(sources),
        )
        .limit(len(sources) + 1)
    ).all()
    if len(retained) != len(sources) or any(
        item.contribution_id != sources[item.entity_id]["id"]
        or item.row_key != sources[item.entity_id]["row_key"]
        for item in retained
    ):
        raise ValueError("Relationship sources are outside the retained entity checkpoint")
    # Keep kind fixed for each batch so the existing (run, generation, kind,
    # key) index can bound the lookup instead of expanding thousands of pairs.
    found = set()
    for kind in sorted({kind for kind, _ in retained_keys}):
        check_cancel()
        values = session.exec(
            select(key.key).where(
                key.run_id == checkpoint,
                key.generation == generation,
                key.kind == kind,
                col(key.key).in_(
                    [value for item_kind, value in retained_keys if item_kind == kind]
                ),
            )
        ).all()
        found.update((kind, value) for value in values)
    if found != retained_keys:
        raise ValueError("Relationship evidence is not covered by the retained key ledgers")
    check_cancel()
    return RetainedRelationshipPage(tuple(observations), keys[-1], len(keys) < page_size)


def _verify_relationship_ids(session, *, mapping, table, ids, by_type, envelope, check_cancel):
    """Verify bounded current edge values and provenance, without coverage claims."""
    edges = session.exec(
        select(EntityRelationship)
        .where(
            col(EntityRelationship.id).in_(ids),
            EntityRelationship.project_id == mapping.project_id,
            col(EntityRelationship.tenant_id).is_not_distinct_from(mapping.tenant_id),
            owned_by_clause(EntityRelationship, mapping.project_branch_id),
        )
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    ).all()
    if len(edges) != len(ids) or any(edge.relationship_type not in by_type for edge in edges):
        raise ValueError("Retained relationships are missing, unowned or outside the mapping")
    sources = _bindings(session, mapping, {edge.from_entity_id for edge in edges})
    targets = {}
    for kind, item in by_type.items():
        target_mapping = item.target_mapping
        target_table = session.get(DataTable, target_mapping.datatable_id, populate_existing=True)
        group = {edge.to_entity_id for edge in edges if edge.relationship_type == kind}
        if not group:
            continue
        if (
            target_table is None
            or target_table.archived_at is not None
            or target_table.live_transaction_id is None
        ):
            raise ValueError("Relationship target table is unavailable")
        bindings = _bindings(session, target_mapping, group)
        if any(
            binding["source_transaction_id"] != target_table.live_transaction_id
            for binding in bindings.values()
        ):
            raise ValueError("Relationship target identities do not match current source")
        targets[kind] = bindings
    endpoints = {edge.from_entity_id for edge in edges} | {edge.to_entity_id for edge in edges}
    visible = dict(
        session.exec(
            select(Entity.id, Entity.entity_type)
            .where(
                col(Entity.id).in_(endpoints),
                Entity.project_id == mapping.project_id,
                col(Entity.tenant_id).is_not_distinct_from(mapping.tenant_id),
                owned_by_clause(Entity, mapping.project_branch_id),
            )
            .with_for_update(read=True)
        ).all()
    )
    if set(visible) != endpoints or any(
        visible.get(edge.from_entity_id) != mapping.mapping_config["entity_type"]
        or visible.get(edge.to_entity_id)
        != by_type[edge.relationship_type].target_mapping.mapping_config["entity_type"]
        for edge in edges
    ):
        raise ValueError("Relationship endpoints are outside the mapping scope")
    # A bound tenant uses equality (or IS NULL), preserving the index prefix.
    evidence = session.exec(
        select(OntologyRelationshipContribution)
        .where(
            col(OntologyRelationshipContribution.relationship_id).in_(ids),
            OntologyRelationshipContribution.project_id == mapping.project_id,
            col(OntologyRelationshipContribution.tenant_id) == mapping.tenant_id,
            OntologyRelationshipContribution.projector_id == envelope.projector_id,
            OntologyRelationshipContribution.status == "active",
            owned_by_clause(OntologyRelationshipContribution, mapping.project_branch_id),
        )
        .limit(len(ids) + 1)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    ).all()
    by_edge = {item.relationship_id: item for item in evidence}
    if len(evidence) != len(ids) or len(by_edge) != len(ids):
        raise ValueError("Recovery requires one retained legacy evidence record per relationship")
    observations = []
    retained_keys = set()
    for edge in sorted(edges, key=lambda item: str(item.id)):
        check_cancel()
        source = sources[edge.from_entity_id]
        target = targets[edge.relationship_type][edge.to_entity_id]
        rel = by_type[edge.relationship_type].relationship
        evidence_row = by_edge[edge.id]
        expected_key = verify_relationship_evidence(
            edge=edge,
            evidence=evidence_row,
            source=source,
            target=target,
            relationship=rel,
            mapping=mapping,
            table=table,
            envelope=envelope,
        )
        retained_keys.update(
            {
                ("relationship_key", expected_key),
                ("assertion_id", str(tabular_assertion_id(expected_key))),
            }
        )
        observations.append(
            {
                "id": str(edge.id),
                "updated_at": edge.updated_at,
                "evidence_id": str(evidence_row.id),
                "evidence_updated_at": evidence_row.updated_at,
                "source": source,
                "target": target,
                "relationship_type": edge.relationship_type,
                "valid_from": edge.valid_from,
                "valid_to": edge.valid_to,
            }
        )
    return observations, retained_keys


def _bindings(session, mapping, entity_ids):
    c = EntityTabularContribution
    rows = session.exec(
        select(
            c.id, c.entity_id, c.row_key, c.identity_values, c.source_transaction_id, c.updated_at
        )
        .where(
            c.mapping_id == mapping.id,
            c.datatable_id == mapping.datatable_id,
            c.project_id == mapping.project_id,
            col(c.tenant_id).is_not_distinct_from(mapping.tenant_id),
            owned_by_clause(c, mapping.project_branch_id),
            col(c.entity_id).in_(entity_ids),
            col(c.relationship_id).is_(None),
            col(c.relationship_key).is_(None),
            col(c.error).is_(None),
        )
        .limit(len(entity_ids) + 1)
        .with_for_update(read=True)
    ).all()
    result = {row.entity_id: dict(row._mapping) for row in rows}
    if (
        len(rows) != len(entity_ids)
        or set(result) != entity_ids
        or any(row.row_key != _row_key(mapping.datatable_id, row.identity_values) for row in rows)
    ):
        raise ValueError("Recovery requires unique canonical relationship endpoint bindings")
    return result


def _direct_targets(mapping, resolved):
    configured = mapping.mapping_config.get("relationship_mappings", [])
    by_type = {}
    if len(resolved) != len(configured) or not 1 <= len(resolved) <= 16:
        raise ValueError("Recovery requires bounded resolved direct relationships")
    for item in resolved:
        rel, target = item.relationship, item.target_mapping
        matches = [r for r in configured if r["relationship_type"] == rel["relationship_type"]]
        if (
            target.status != "active"
            or len(matches) != 1
            or rel["relationship_type"] in by_type
            or rel.get("join_table_id")
            or rel.get("source_value_format", "scalar") != "scalar"
            or {k: v for k, v in rel.items() if k != "source_value_format"}
            != {k: v for k, v in matches[0].items() if k != "source_value_format"}
            or (target.project_id, target.tenant_id, target.project_branch_id)
            != (mapping.project_id, mapping.tenant_id, mapping.project_branch_id)
            or str(target.datatable_id) != str(rel["target_datatable_id"])
        ):
            raise ValueError("Recovery relationship definition or target scope is unsupported")
        by_type[rel["relationship_type"]] = item
    return by_type


def verify_relationship_evidence(
    *, edge, evidence, source, target, relationship, mapping, table, envelope
):
    expected_key = relationship_contribution_key(
        relationship=relationship,
        mapping_id=mapping.id,
        row_key=source["row_key"],
        from_entity_id=edge.from_entity_id,
        to_entity_id=edge.to_entity_id,
    )
    tabular = {
        "mapping_id": str(mapping.id),
        "datatable_id": str(table.id),
        "row_key": source["row_key"],
        "relationship_key": expected_key,
        "projector_key": "tabular_relationship_join",
    }
    locator = datatable_cell_source_locator(
        row_key=source["row_key"],
        identity=source["identity_values"],
        columns=relationship["source_columns"],
        source_transaction_id=table.live_transaction_id,
    )
    if (
        source["entity_id"] != edge.from_entity_id
        or target["entity_id"] != edge.to_entity_id
        or source["source_transaction_id"] != table.live_transaction_id
        or set(source["identity_values"]) != set(mapping.mapping_config["identity_columns"])
        or set(target["identity_values"]) != set(relationship["target_identity_columns"])
        or (edge.properties or {}).get("_tabular") != tabular
        or evidence.contribution_key != expected_key
        or evidence.relationship_properties != {"_tabular": tabular}
        or evidence.evidence_locator != locator
        or evidence.evidence_summary is not None
        or evidence.polarity != "asserted"
        or evidence.status != "active"
        or (
            evidence.from_entity_id,
            evidence.to_entity_id,
            evidence.relationship_id,
            evidence.relationship_type,
        )
        != (edge.from_entity_id, edge.to_entity_id, edge.id, relationship["relationship_type"])
        or any(
            getattr(item, field) != expected
            for item in (edge, evidence)
            for field, expected in {
                "source_asset_kind": "datatable",
                "source_asset_id": table.id,
                "projector_id": envelope.projector_id,
                "write_scope": envelope.write_scope,
                "confidence": envelope.confidence,
                "review_status": envelope.review_status,
                "source_locator": envelope.source.locator,
                "output_locator": None,
            }.items()
        )
    ):
        raise ValueError("Relationship bindings or provenance differ from the retained mapping")
    return expected_key
