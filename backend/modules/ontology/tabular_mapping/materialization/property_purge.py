"""Set-based purge of mapping-undeclared entity property keys after a run."""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    branch_overlay_predicate_sql,
    branch_scope_sql_params,
    exact_branch_predicate_sql,
)
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.entity_types.crud import get_type_definition_by_name
from backend.modules.ontology.geo.bindings import geo_bindings_for_project
from backend.modules.ontology.geo.writer import sync_geo_positions_for_entities
from backend.modules.ontology.property_values.service import (
    sync_property_values_for_entity_ids,
)
from backend.modules.ontology.source_writeback.holds import HOLD_KEY, reconcile_holds
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    mapped_property_names,
)
from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
    materialization_input_write,
)
from backend.modules.ontology.tabular_mapping.materialization.planner_hints import (
    bitmap_heap_reads,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    report_chunked,
)
from backend.modules.ontology.timeseries.native_shadow import SHADOW_MARKER


def _tenant_sql(alias: str) -> str:
    return f"((:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id)"


def type_declared_property_names(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
) -> set[str]:
    """The property names the entity type's definition declares, or none
    when the type is undeclared (ad-hoc types carry only what a mapping
    writes)."""

    definition = get_type_definition_by_name(
        session, tenant_id=tenant_id, project_id=project_id, name=entity_type
    )
    if definition is None:
        return set()
    return {
        str(item["name"])
        for item in (definition.properties or [])
        if isinstance(item, dict) and item.get("name")
    }


def purge_stale_entity_properties(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    materialized_entity_ids: set[uuid.UUID],
    projection_run_id: uuid.UUID | None,
    progress_callback: ProgressCallback | None = None,
) -> list[uuid.UUID]:
    """Return the ids whose ``properties`` the purge rewrote."""

    # Statics AND time-series latest-value shadows: both are mapping-declared
    # names the purge must treat as live, and the same subtraction is exactly
    # what removes a shadow (and, via the sidecar sync, its typed row) when a
    # time-series property is dropped from the mapping.
    declared_property_names = {item["property"] for item in validation.property_mappings} | {
        spec["property"] for spec in validation.time_series_properties
    }
    return purge_unsupported_entity_properties(
        session,
        mapping=mapping,
        entity_type=validation.entity_type,
        own_property_names=declared_property_names,
        tenant_id=tenant_id,
        entity_ids=materialized_entity_ids,
        projection_run_id=projection_run_id,
        progress_callback=progress_callback,
    )


def purge_unsupported_entity_properties(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    entity_type: str,
    own_property_names: set[str],
    tenant_id: uuid.UUID | None,
    entity_ids: set[uuid.UUID],
    projection_run_id: uuid.UUID | None,
    progress_callback: ProgressCallback | None = None,
) -> list[uuid.UUID]:
    """Drop keys no surviving source declares, then re-assert the overlay.

    A key survives when ``own_property_names`` names it (``mapping``'s
    current declaration, empty once ``mapping`` no longer contributes to these
    entities), when the entity type declares it, when the entity's own action
    writeback owns it, or when any mapping with a surviving tabular
    contribution to the entity declares it, or when another writer recorded
    an active source for the value. Return the rewritten ids.
    """

    if not entity_ids:
        return []
    # A property the entity TYPE declares but this mapping does not map is
    # another writer's: a model, an analyst's script, a second feed. The
    # purge exists to drop what this mapping used to write and no longer
    # does, not to strip an entity of everything its type says it carries.
    # Otherwise a rematerialization of a feed erases values people entered
    # by hand. Keys the type does not declare stay purgeable as before.
    allowed_property_names = own_property_names | type_declared_property_names(
        session,
        project_id=mapping.project_id,
        tenant_id=tenant_id,
        entity_type=entity_type,
    )
    bindings = geo_bindings_for_project(session, project_id=mapping.project_id, tenant_id=tenant_id)
    purge_chunk = 5000
    ids_list = list(entity_ids)
    # Each chunk report is a cancellation probe. Its own stage name, because
    # its denominator is entities, not the enclosing pass's step counter.
    #
    # SET-BASED, per-entity work only for the CHANGED minority. The old
    # form ORM-loaded every materialized entity (with its full JSONB) and
    # filtered keys in Python, which is minutes of work on a large
    # run. Two statements do the same:
    #
    # 1. Purge: for entities no document contributed to, rebuild
    #    ``properties`` keeping only the allowed names, ``_tabular``, that
    #    entity's own action-owned keys (per entity, so one object's owned
    #    key cannot keep a sibling's stale key alive), and the names every
    #    mapping with a surviving contribution to that entity declares. A
    #    record another mapping owns keeps its owner's keys, and loses an
    #    attached mapping's keys once that mapping's rows stop contributing.
    #    An entity with a contribution from a mapping missing from
    #    ``contributor_names`` (one that landed after the names were read)
    #    is left alone rather than judged on a partial picture.
    # 2. Overlay: re-assert ownership precedence over every entity in the
    #    chunk. ``reapply_ownership_overlay`` (ownership.py) documents it and
    #    is this statement's Python twin: the two must keep agreeing.
    #
    # JSONB expression style mirrors the activation read-model fold
    # (revision_read_model.py), which writes the same shapes into
    # ``entities.properties`` on production daily. The ``::jsonb`` casts are
    # load-bearing: the production column is ``json``, not ``jsonb``.
    #
    # Raw SQL bypasses the ORM's ambient branch hooks, so every scoped table
    # restates its own scoping through the contract's own predicate builders:
    # entities are written only in the ambient scope (the write guard's
    # rule), entity_profiles and entity_document_contributions are
    # EXACT-scoped reads, and entity_tabular_contributions is an overlay
    # read.
    entity_write_scope = exact_branch_predicate_sql("entity_row")
    profile_scope = exact_branch_predicate_sql("profile")
    candidate_profile_scope = exact_branch_predicate_sql("candidate")
    doc_scope = exact_branch_predicate_sql("doc")
    provenance_scope = exact_branch_predicate_sql("prov")
    contribution_scope = branch_overlay_predicate_sql("contribution")

    def _profile_layer_sql(column: str) -> str:
        # Python twin: ``(layer or {}).get("properties") or {}``. A stored
        # JSON ``null`` (or a missing profile row) must collapse to ``{}`` --
        # ``object || 'null'::jsonb`` silently degrades into array concat.
        return (
            f"CASE WHEN jsonb_typeof(profile.{column} -> 'properties') = 'object' "
            f"THEN profile.{column} -> 'properties' ELSE '{{}}'::jsonb END"
        )

    action_layer = _profile_layer_sql("action_writeback")
    human_layer = _profile_layer_sql("user_overrides")
    history_names = (  # shown from dated history, newer than either layer
        f"ARRAY(SELECT jsonb_array_elements_text(CASE WHEN jsonb_typeof("
        f"entity_row.properties::jsonb -> '{SHADOW_MARKER}') = 'array' "
        f"THEN entity_row.properties::jsonb -> '{SHADOW_MARKER}' ELSE '[]'::jsonb END))"
    )

    # A value whose own writer recorded where it came from (a pipeline's
    # property writeback, a document assertion) is that writer's, not a
    # mapping's to drop. Its provenance has no mapping. Otherwise a rerun
    # of the source tables erases every model-computed value while its
    # provenance is still active. Those names are read once per chunk (``writer_sourced``): a
    # correlated EXISTS per key flipped the plan to a sequential scan of every profile in the
    # database per chunk, and runs on a large project outlived their statement budget.
    def _kept_key_sql(key: str) -> str:
        return f"""(
            {key} = ANY(CAST(:allowed_names AS text[]))
            OR owned.properties ? {key}
            OR {key} = ANY(contributed.names)
            OR {key} = ANY(sourced.names)
        )"""

    purge_stmt = text(
        f"""
        WITH protected AS MATERIALIZED (
            SELECT doc.entity_id
            FROM entity_document_contributions doc
            WHERE doc.entity_id = ANY(CAST(:chunk_ids AS uuid[]))
              AND doc.project_id = :project_id
              AND {doc_scope}
              AND {_tenant_sql("doc")}
            UNION
            SELECT contribution.entity_id
            FROM entity_tabular_contributions contribution
            WHERE contribution.entity_id = ANY(CAST(:chunk_ids AS uuid[]))
              AND contribution.project_id = :project_id
              AND {contribution_scope}
              AND {_tenant_sql("contribution")}
              AND NOT (CAST(:contributor_names AS jsonb) ? contribution.mapping_id::text)
        ),
        contributor_allowed AS (
            SELECT contribution.entity_id, array_agg(DISTINCT declared.name) AS names
            FROM entity_tabular_contributions contribution
            CROSS JOIN LATERAL jsonb_array_elements_text(
                CAST(:contributor_names AS jsonb) -> contribution.mapping_id::text
            ) declared(name)
            WHERE contribution.entity_id = ANY(CAST(:chunk_ids AS uuid[]))
              AND contribution.project_id = :project_id
              AND {contribution_scope}
              AND {_tenant_sql("contribution")}
            GROUP BY contribution.entity_id
        ),
        writer_sourced AS MATERIALIZED (
            SELECT prov.entity_id, array_agg(DISTINCT prov.property_name) AS names
            FROM ontology_property_provenance prov
            WHERE prov.entity_id = ANY(CAST(:chunk_ids AS uuid[]))
              AND prov.status = 'active'
              AND prov.mapping_id IS NULL
              AND {provenance_scope}
            GROUP BY prov.entity_id
        ),
        eligible AS (
            SELECT entity_row.id
            FROM entities entity_row
            WHERE entity_row.id = ANY(CAST(:chunk_ids AS uuid[]))
              AND entity_row.project_id = :project_id
              AND {_tenant_sql("entity_row")}
              AND {entity_write_scope}
              AND entity_row.properties IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM protected
                  WHERE protected.entity_id = entity_row.id
              )
        ),
        rewritten AS (
            SELECT entity_row.id,
                   (
                       SELECT COALESCE(jsonb_object_agg(kv.key, kv.value), '{{}}'::jsonb)
                       FROM jsonb_each(entity_row.properties::jsonb) kv
                       WHERE {_kept_key_sql("kv.key")}
                   ) AS kept
            FROM entities entity_row
            JOIN eligible ON eligible.id = entity_row.id
            -- One profile per entity in a scope (uq_entity_profiles_entity).
            -- A lateral keeps it an index lookup per entity: as a join the
            -- planner hashed every profile in the database for each chunk.
            LEFT JOIN LATERAL (
                SELECT candidate.action_writeback
                FROM entity_profiles candidate
                WHERE candidate.entity_id = entity_row.id
                  AND {candidate_profile_scope}
                LIMIT 1
            ) profile ON TRUE
            CROSS JOIN LATERAL (SELECT {action_layer} AS properties) owned
            CROSS JOIN LATERAL (
                SELECT COALESCE(
                    (SELECT allowed.names FROM contributor_allowed allowed
                     WHERE allowed.entity_id = entity_row.id),
                    ARRAY[]::text[]
                ) AS names
            ) contributed
            CROSS JOIN LATERAL (
                SELECT COALESCE(
                    (SELECT writer.names FROM writer_sourced writer
                     WHERE writer.entity_id = entity_row.id),
                    ARRAY[]::text[]
                ) AS names
            ) sourced
            WHERE EXISTS (
                SELECT 1
                FROM jsonb_object_keys(entity_row.properties::jsonb) keys(key)
                WHERE NOT {_kept_key_sql("keys.key")}
            )
        )
        UPDATE entities entity_row
        SET properties = rewritten.kept,
            updated_at = :timestamp,
            projection_run_id = COALESCE(
                CAST(:projection_run_id AS uuid), entity_row.projection_run_id
            )
        FROM rewritten
        WHERE entity_row.id = rewritten.id
          AND entity_row.properties::jsonb IS DISTINCT FROM rewritten.kept
        RETURNING entity_row.id
        """
    )
    overlay_stmt = text(
        f"""
        WITH merged AS (
            SELECT entity_row.id,
                   COALESCE(entity_row.properties::jsonb, '{{}}'::jsonb)
                       || (({action_layer} || {human_layer}) - {history_names}) AS kept
            FROM entities entity_row
            JOIN entity_profiles profile
                ON profile.entity_id = entity_row.id AND {profile_scope}
            WHERE entity_row.id = ANY(CAST(:chunk_ids AS uuid[]))
              AND {_tenant_sql("entity_row")}
              AND {entity_write_scope}
              AND ({action_layer} <> '{{}}'::jsonb OR {human_layer} <> '{{}}'::jsonb)
        )
        UPDATE entities entity_row
        SET properties = merged.kept,
            updated_at = :timestamp
        FROM merged
        WHERE entity_row.id = merged.id
          AND COALESCE(entity_row.properties::jsonb, '{{}}'::jsonb)
              IS DISTINCT FROM merged.kept
        RETURNING entity_row.id
        """
    )
    base_params: dict[str, Any] = {
        "project_id": mapping.project_id,
        "tenant_id": tenant_id,
        "allowed_names": sorted(allowed_property_names | {"_tabular", SHADOW_MARKER, HOLD_KEY}),
        "timestamp": utcnow(),
        "projection_run_id": projection_run_id,
        **branch_scope_sql_params(),
    }
    overlay_touched_all: list[uuid.UUID] = []
    purged_all: list[uuid.UUID] = []
    contributor_configs: dict[uuid.UUID, list[str]] = {}
    for chunk in report_chunked(
        progress_callback, "purging_stale_properties", ids_list, purge_chunk
    ):
        params = {
            **base_params,
            "chunk_ids": list(chunk),
            "contributor_names": json.dumps(
                _contributor_property_names(
                    session,
                    known=contributor_configs,
                    entity_ids=chunk,
                    project_id=mapping.project_id,
                    tenant_id=tenant_id,
                )
            ),
        }
        # Both statements start from thousands of entity ids on cold pages.
        with bitmap_heap_reads(session):
            with materialization_input_write(session, "entity", chunk):
                purged_ids = [row[0] for row in session.execute(purge_stmt, params).all()]
            with materialization_input_write(session, "entity", chunk):
                # Lodge edits held against source values settle before the overlay.
                held_ids = reconcile_holds(session, mapping=mapping, entity_ids=chunk)
                overlay_touched_ids = [
                    row[0] for row in session.execute(overlay_stmt, params).all()
                ]
        purged_all.extend(uuid.UUID(str(purged_id)) for purged_id in purged_ids)
        overlay_touched_all.extend([*overlay_touched_ids, *held_ids])
        changed_ids = set(purged_ids) | set(overlay_touched_ids) | set(held_ids)
        if not changed_ids:
            continue
        # The rows just changed under the ORM's feet; expired instances make
        # the reloads below read the post-UPDATE truth.
        changed_entities = list(
            session.scalars(
                select(Entity)
                .where(col(Entity.id).in_(list(changed_ids)))
                .execution_options(populate_existing=True)
            )
        )
        # Purging undeclared keys can remove the very properties a geo binding
        # reads, which must turn the entity's placement into a stated
        # ``missing`` rather than leave the old coordinate on the map. Overlay
        # writes can change bound values the same way, so both re-place.
        sync_geo_positions_for_entities(session, changed_entities, bindings_by_type=bindings)
    # The overlay's writers changed ``properties``, so the typed sidecar
    # re-derives for exactly those entities -- one bulk call, because the
    # sync re-reads the project's definitions and geo bindings per call and
    # chunks internally anyway. Purged-only entities are re-derived later in
    # the run by ``finalize_materialized_entity_views``.
    if overlay_touched_all:
        sync_property_values_for_entity_ids(
            session,
            tenant_id=tenant_id,
            project_id=mapping.project_id,
            entity_ids=overlay_touched_all,
        )
    return purged_all


def _contributor_property_names(
    session: Session,
    *,
    known: dict[uuid.UUID, list[str]],
    entity_ids: Sequence[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[str, list[str]]:
    """Each mapping contributing to ``entity_ids``, with the names it declares.

    ``known`` carries the names already read for earlier chunks of one purge.
    """

    mapping_ids = set(
        session.scalars(
            text(
                f"""
                SELECT DISTINCT contribution.mapping_id
                FROM entity_tabular_contributions contribution
                WHERE contribution.entity_id = ANY(CAST(:entity_ids AS uuid[]))
                  AND contribution.project_id = :project_id
                  AND {branch_overlay_predicate_sql("contribution")}
                  AND {_tenant_sql("contribution")}
                """
            ),
            {
                "entity_ids": list(entity_ids),
                "project_id": project_id,
                "tenant_id": tenant_id,
                **branch_scope_sql_params(),
            },
        )
    )
    unread = mapping_ids - known.keys()
    if unread:
        for mapping_id, config in session.execute(
            select(TabularOntologyMapping.id, TabularOntologyMapping.mapping_config).where(
                col(TabularOntologyMapping.id).in_(unread)
            )
        ):
            known[mapping_id] = mapped_property_names(config)
    return {str(mapping_id): known[mapping_id] for mapping_id in mapping_ids if mapping_id in known}


__all__ = [
    "purge_stale_entity_properties",
    "purge_unsupported_entity_properties",
]
