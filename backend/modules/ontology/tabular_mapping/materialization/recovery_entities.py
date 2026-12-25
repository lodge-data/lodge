"""Verify retained entity values without rewriting source or entity records."""

import json

from sqlmodel import col, select

from backend.core.ontology.branch_visibility import is_owned_by
from backend.core.ontology.registry.property_merging import preserve_time_series_properties
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.identity_resolution.revisions.merged_members import (
    resolution_merged_member_ids,
)
from backend.modules.ontology.projection.contract import generated_entity_projection_column_values
from backend.modules.ontology.projection.materialization_baseline import _as_utc
from backend.modules.ontology.source_writeback.holds import held_out
from backend.modules.ontology.tabular_mapping.common import (
    _entity_output_properties,
    _json_safe_scalar,
)
from backend.modules.ontology.tabular_mapping.materialization.compiled_rows import (
    PreparedCompiledRow,
    prepare_compiled_row_batch,
)
from backend.modules.ontology.tabular_mapping.materialization.entities import (
    new_tabular_entity_values,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_entity_updates import (
    _STABLE_SCALAR_COLUMNS,
)
from backend.modules.ontology.tabular_mapping.materialization.row_values import tabular_source_base
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_store import (
    PREPARED_TIME_SERIES_SHADOWS,
    time_series_shadows_for_row,
)


def verify_retained_entity_page(
    session, *, page, mapping, table, validation, projection_envelope, check_cancel
):
    """Compare current values with the normal compiler's retained row products.

    Read locks last until the caller's transaction ends. They are not a durable
    completion certificate: the worker must fence revisions across phase commits.
    Logical Main ownership permits intentionally retained merged-branch labels.
    """
    if validation.row_filter:
        raise ValueError("Entity verification context differs from the retained mapping")
    verified = verify_bound_entity_rows(
        session,
        rows=page.rows,
        identity_field="identity_filter",
        mapping=mapping,
        table=table,
        validation=validation,
        projection_envelope=projection_envelope,
        check_cancel=check_cancel,
    )

    return len(verified)


def verify_bound_entity_rows(
    session,
    *,
    rows,
    identity_field,
    mapping,
    table,
    validation,
    projection_envelope,
    check_cancel,
    shared_owner_pins=None,
):
    """Compare already-bound source products; the caller supplies binding and coverage proof."""
    check_cancel()
    if identity_field not in {"identity_filter", "identity_values"}:
        raise ValueError("Unknown entity binding identity field")
    if len(rows) > 2000:
        raise ValueError("Entity verification requires a bounded retained page")
    envelope = projection_envelope
    if (
        (envelope.project_id, envelope.tenant_id, envelope.project_branch_id)
        != (mapping.project_id, mapping.tenant_id, mapping.project_branch_id)
        or envelope.source.asset_kind.value != "datatable"
        or envelope.source.asset_id != table.id
        or validation.aggregation != "time_series"
    ):
        raise ValueError("Entity verification context differs from the retained mapping")
    if not rows:
        return {}
    ids = [row["entity_id"] for row in rows]
    if len(set(ids)) != len(ids):
        raise ValueError("Retained page repeats an entity")
    entities = session.exec(
        select(Entity)
        .where(
            col(Entity.id).in_(ids),
            Entity.project_id == mapping.project_id,
            Entity.tenant_id == mapping.tenant_id,
        )
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    ).all()
    by_id = {entity.id: entity for entity in entities}
    if len(by_id) != len(ids):
        raise ValueError("Retained entity is missing or outside the recovery scope")
    merged = resolution_merged_member_ids(session, project_ids={mapping.project_id}, entity_ids=ids)
    payloads = [row["payload"] for row in rows]
    source_columns = sorted(
        {key for row in payloads for key in row if key != PREPARED_TIME_SERIES_SHADOWS}
    )
    compiled = prepare_compiled_row_batch(
        payloads,
        validation=validation,
        source_column_names=source_columns,
        row_key_prefix='{"datatable_id":' + json.dumps(str(table.id)) + ',"identity":',
        native_source_rows=True,
    )
    projections = {}
    for offset, row in enumerate(rows):
        check_cancel()
        entity = by_id[row["entity_id"]]
        prepared = compiled[offset]
        if (
            not isinstance(prepared, PreparedCompiledRow)
            or prepared.row_key != row["row_key"]
            or _stable_properties(prepared.identities) != _stable_properties(row[identity_field])
            or _as_utc(entity.updated_at) != _as_utc(row["entity_revision"])
            or not is_owned_by(entity, mapping.project_branch_id, session=session)
        ):
            raise ValueError("Retained entity identity, scope or revision changed")
        properties = dict(prepared.properties)
        properties.update(
            {
                prop: _json_safe_scalar(value)
                for prop, value in time_series_shadows_for_row(
                    prepared.row, row_key=prepared.row_key, lookup=None, trust_prepared=True
                ).items()
                if value not in (None, "")
            }
        )
        properties["_tabular"] = {
            **tabular_source_base(mapping, table),
            "row_key": prepared.row_key,
            "identity": prepared.identities,
        }
        if validation.time_series_property_names:
            properties["_tabular"]["time_series_properties"] = sorted(
                validation.time_series_property_names
            )
        projection = generated_entity_projection_column_values(
            envelope,
            properties=_entity_output_properties(
                properties, derived=validation.time_series_property_names
            ),
        )
        if shared_owner_pins is not None:
            from backend.modules.ontology.tabular_mapping.materialization import (
                recovery_shared_entity,
            )

            witness = recovery_shared_entity.shared_entity_owner(
                session, entity=entity, mapping=mapping, table=table, binding=row, merged=merged
            )
            if witness is not None:
                shared_owner_pins[entity.id] = witness
                projections[entity.id] = projection
                continue
        expected = new_tabular_entity_values(
            mapping=mapping,
            datatable=table,
            validation=validation,
            canonical_name=prepared.canonical_name,
            properties=properties,
            projection_envelope=envelope,
            entity_id=entity.id,
            projection_column_values=projection,
        )
        previous = entity.properties or {}
        merged_properties = preserve_time_series_properties(
            {**previous, **held_out(previous, properties)}, (previous,)
        )
        scalar_fields = [field for field in _STABLE_SCALAR_COLUMNS if field != "project_branch_id"]
        if (
            entity.canonical_name != expected["canonical_name"]
            or expected["canonical_name"] not in (entity.aliases or [])
            or entity.entity_type != expected["entity_type"]
            or (entity.archived_at is not None and entity.id not in merged)
            or entity.context_summary is None
            or entity.output_locator != expected["output_locator"]
            or any(getattr(entity, field) != expected[field] for field in scalar_fields)
            or _stable_properties(previous) != _stable_properties(merged_properties)
        ):
            raise ValueError(f"Retained entity values differ from prepared output: {entity.id}")
        projections[entity.id] = projection
    check_cancel()
    return projections


def _stable_properties(properties):
    # Normal materialization excludes the volatile ingest marker. Canonical JSON
    # also keeps booleans distinct from numbers (Python's True == 1 must not certify
    # a different property value). Numeric representation differences fail closed.
    result = dict(properties)
    metadata = result.get("_tabular")
    if isinstance(metadata, dict):
        result["_tabular"] = {
            key: value for key, value in metadata.items() if key != "source_transaction_id"
        }
    return json.dumps(result, sort_keys=True, separators=(",", ":"), allow_nan=False)
