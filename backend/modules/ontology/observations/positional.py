"""Ingest positional observations from any feed as replayable ontology tracks.

A transit agency's vehicle poll and a webcam's object detections are the same
operation wearing different clothes: something reported where a thing was at an
instant, and the ontology should end up holding one entity per thing with its
positions as a time series.

They differ in exactly three places, all of them data rather than logic. What
the entity type is called, which column carries identity, and which columns are
the time series. Everything else -- the datatable, the upsert, the mapping, the
decision about whether materialization is even needed -- is identical, and was
previously written once per feed.

The identity column is the interesting difference and worth being explicit
about. A GTFS feed hands you a stable ``vehicle_id``, so identity arrives with
the observation. Nothing hands that to a camera: two cameras produce two private
tracklet id spaces, and deciding they refer to one object is the hard problem.
This module takes no position on that. It requires the caller to have already
decided, which keeps resolution free to become arbitrarily smarter -- spatial
gating, a multimodal judge over crops, corroboration across modalities -- with
no change here.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone
from typing import Any

import pandas as pd
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.core.public_errors import public_error_text
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.transactions import commit_append, commit_upsert
from backend.models.knowledge.entity_type_definitions import (
    PROPERTY_TEMPORAL,
    UNDATED_PROPERTY_TYPES,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.asset_graph.core.downstream_policy import (
    DOWNSTREAM_POLICY_PIPELINE_DEFERRED,
)
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.entity_types.crud import (
    create_type_definition,
)
from backend.modules.ontology.observations.identity_claims import ensure_claim_namespaces
from backend.modules.ontology.observations.mapping_bindings import (
    apply_observation_bindings,
    incoming_mapping_row_keys,
    known_mapping_row_keys,
)
from backend.modules.ontology.observations.types import PositionalBatchResult, PositionalFeed
from backend.modules.ontology.tabular_mapping.service import (
    create_manual_tabular_mapping,
    materialize_tabular_ontology_mapping,
)


class ObservationMaterializationFailed(RuntimeError):
    """The mapping's ontology build failed, so its rows have no entities to bind."""


def ingest_positional_observations(
    session: Session,
    *,
    project_id: uuid.UUID,
    feed: PositionalFeed,
    frame: pd.DataFrame,
    actor_id: uuid.UUID | None = None,
) -> PositionalBatchResult:
    """Persist one observation batch and materialize the entities it implies."""

    project = session.get(Project, project_id)
    if project is None:
        raise ValueError(f"project {project_id} not found")
    table, mapping = append_observations(
        session, project=project, feed=feed, frame=frame, actor_id=actor_id
    )
    return apply_observation_rows(
        session,
        project=project,
        datatable=table,
        mapping=mapping,
        frame=frame,
        materialization_source=feed.source,
        projection_trigger_kind=feed.projection_trigger_kind,
        actor_id=actor_id,
    )


def append_observations(
    session: Session,
    *,
    project: Project,
    feed: PositionalFeed,
    frame: pd.DataFrame,
    actor_id: uuid.UUID | None = None,
    connector_config_id: uuid.UUID | None = None,
    append_key: str | None = None,
) -> tuple[DataTable, TabularOntologyMapping]:
    """Append one batch to the feed's DataTable and return it with its mapping.

    Writes table rows, and on first use the entity type and the mapping the feed
    implies. Never writes entities: ``apply_observation_rows`` does that.

    By default rows are upserted on the feed's key. With ``append_key`` they are
    appended as one transaction deduplicated on that key: a caller that already
    guarantees each row once per key (a live window over a cursor) gets an
    append-only history its consumers can read incrementally.
    """

    if frame.empty:
        raise ValueError("an observation batch must contain at least one row")

    # Creating the type is the point; the definition itself is not needed here.
    ensure_feed_type(session, project=project, feed=feed, actor_id=actor_id)
    table = _feed_table(session, project_id=project.id, feed=feed)

    if table is None:
        table = create_table_from_dataframe(
            session=session,
            project_id=project.id,
            display_name=feed.table_display_name,
            df=frame,
            source_filename=feed.source,
            source_path=feed.source,
            physical_name_hint=feed.physical_name_hint,
        )
        table.pk_columns = list(feed.fix_key)
        if connector_config_id is not None:
            table.connector_config_id = connector_config_id
        session.add(table)
    else:
        if table.pk_columns != list(feed.fix_key):
            table.pk_columns = list(feed.fix_key)
            session.add(table)
        # Before the write, not after: the upsert filters the frame against
        # the snapshot it is given.
        if _reconcile_table_columns(table, frame, feed):
            session.add(table)
            session.flush()
        if append_key is not None:
            commit_append(
                session,
                datatable_id=table.id,
                df=frame,
                schema_snapshot=list(table.columns or []),
                idempotency_key=append_key,
                committed_by=actor_id,
                message=f"{feed.table_display_name}: {len(frame)} observations",
                # The caller's pipeline maps these rows itself; a sensor-driven
                # rematerialization of the whole table would only compete with it.
                downstream_policy=DOWNSTREAM_POLICY_PIPELINE_DEFERRED,
            )
        else:
            commit_upsert(
                session,
                datatable_id=table.id,
                df=frame,
                schema_snapshot=list(table.columns or []),
                idempotency_key=_batch_key(frame, feed),
                key_columns=list(feed.fix_key),
                committed_by=actor_id,
                message=f"{feed.table_display_name}: {len(frame)} observations",
                snapshot_on_missing_files=True,
            )

    mapping = active_mapping(session, table)
    if mapping is None:
        mapping = _create_feed_mapping(
            session, table=table, project=project, actor_id=actor_id, feed=feed
        )
    return table, mapping


def apply_observation_rows(
    session: Session,
    *,
    project: Project,
    datatable: DataTable,
    mapping: TabularOntologyMapping,
    frame: pd.DataFrame,
    materialization_source: str,
    projection_trigger_kind: str,
    actor_id: uuid.UUID | None = None,
    relationships: bool = True,
    force_materialization: bool = False,
) -> PositionalBatchResult:
    """Apply the table's active mapping to rows already in the table.

    New identities rematerialize the mapping; rows for known identities only
    announce new track points. Lifecycle and spatial bindings then apply to
    every row. This is the one place observation rows become ontology facts.
    """

    incoming_keys = incoming_mapping_row_keys(
        datatable=datatable,
        mapping_config=dict(mapping.mapping_config or {}),
        frame=frame,
    )
    known_keys = known_mapping_row_keys(
        session,
        mapping=mapping,
        row_keys=set(incoming_keys),
    )
    needs_materialization = force_materialization or any(
        key not in known_keys for key in incoming_keys
    )

    materialization_unresolved = 0
    materialization_failed = 0
    if needs_materialization:
        materialized = materialize_tabular_ontology_mapping(
            session,
            mapping=mapping,
            datatable=datatable,
            tenant_id=project.tenant_id,
            actor_id=actor_id,
            include_inferred_relationships=False,
            materialization_context={"source": materialization_source},
            projection_trigger_kind=projection_trigger_kind,
        )
        if materialized.status == "failed":
            # The bindings below need the entities this build was to create; a
            # failed build would surface only as missing entities.
            raise ObservationMaterializationFailed(
                f"The ontology build of {datatable.display_name} failed: "
                f"{public_error_text(materialized.error or '') or 'no reason was recorded'}"
            )
        materialization_unresolved = materialized.unresolved_target_count or 0
        materialization_failed = materialized.failed_row_count or 0
    else:
        # Existing refs already point at the DataTable's live head, so the
        # append itself makes these observations readable. Announce that the
        # track content changed without paying for a graph rematerialization --
        # otherwise a 3 Hz camera becomes an ontology write amplifier.
        publish_and_persist(
            session,
            build_domain_event(
                tenant_id=project.tenant_id,
                actor_id=actor_id,
                verb="ontology.track.observations_appended",
                asset_kind=AssetKind.DATATABLE.value,
                asset_id=datatable.id,
                project_id=project.id,
                payload={"observation_count": int(len(frame))},
            ),
        )
    binding_result = apply_observation_bindings(
        session,
        project=project,
        datatable=datatable,
        mapping=mapping,
        frame=frame,
        actor_id=actor_id,
        relationships=relationships,
    )

    return PositionalBatchResult(
        datatable_id=datatable.id,
        mapping_id=mapping.id,
        observation_count=int(len(frame)),
        identity_count=len(set(incoming_keys)),
        rematerialized=bool(needs_materialization),
        spatial_projection_count=binding_result.spatial_projection_count,
        state_observation_count=binding_result.state_observation_count,
        relationships_asserted=binding_result.relationships_asserted,
        failed_rows=materialization_failed,
        relationships_unresolved=(
            binding_result.relationships_unresolved + materialization_unresolved
        ),
    )


def ensure_feed_type(
    session: Session,
    *,
    project: Project,
    feed: PositionalFeed,
    actor_id: uuid.UUID | None,
) -> EntityTypeDefinition:
    existing = session.exec(
        select(EntityTypeDefinition)
        .where(col(EntityTypeDefinition.project_id) == project.id)
        .where(col(EntityTypeDefinition.name) == feed.entity_type)
        .where(main_owned_clause(EntityTypeDefinition))
    ).first()
    if existing is not None:
        return existing
    # The feed says which columns it records over time; the type says the same.
    dated = {str(spec.get("property")) for spec in feed.time_series}
    return create_type_definition(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=feed.entity_type,
        display_name=feed.entity_display_name,
        description=feed.entity_description,
        properties=[
            prop
            if PROPERTY_TEMPORAL in prop or prop.get("type") in UNDATED_PROPERTY_TYPES
            else {**prop, PROPERTY_TEMPORAL: prop.get("name") in dated}
            for prop in feed.properties
        ],
        geo_track_binding=feed.geo_track_binding,
        operational_config=feed.operational_config,
        stratum=feed.stratum,
        icon=feed.icon,
        color=feed.color,
        created_by=actor_id,
    )


def _feed_mapping_config(feed: PositionalFeed) -> dict[str, Any]:
    """The mapping a feed spec implies, in one place.

    The adapter owns this bootstrap only. Once approved, the active mapping is
    operator-owned and ingestion does not rewrite it from code defaults.
    """

    config: dict[str, Any] = {
        "entity_type": feed.entity_type,
        "display_name": feed.entity_display_name,
        "aggregation": "time_series",
        # One identity is one object, whatever produced the observation.
        "identity_columns": [feed.identity_column],
        "name_column": feed.name_column,
        "property_mappings": list(feed.property_mappings),
        "relationship_mappings": list(feed.relationship_mappings),
        "time_series_properties": list(feed.time_series),
    }
    if feed.observation_bindings:
        config["observation_bindings"] = dict(feed.observation_bindings)
    if feed.identity_resolution:
        config["identity_resolution"] = dict(feed.identity_resolution)
    return config


def _reconcile_table_columns(table: DataTable, frame: pd.DataFrame, feed: PositionalFeed) -> bool:
    """Widen the stored schema to cover columns the batch actually carries.

    ``commit_upsert`` writes against ``schema_snapshot``, so a column the table
    has never heard of is dropped on the way in rather than raising. A feed
    spec that grows therefore produces rows missing the new fields, with
    nothing anywhere reporting a problem.

    Widening is safe for existing data: the multi-file read builds its view
    with ``UNION ALL BY NAME``, so files written before the column existed
    return NULL for it instead of failing.
    """

    declared = {
        str(prop.get("name")): str(prop.get("type") or "TEXT")
        for prop in (*feed.properties, *feed.evidence_columns)
        if isinstance(prop, dict) and prop.get("name")
    }
    existing = list(table.columns or [])
    known = {str(column.get("name")) for column in existing if isinstance(column, dict)}
    added = [
        {"name": name, "type": declared.get(name, "TEXT")}
        for name in frame.columns
        if str(name) not in known
    ]

    if not added:
        return False
    # Schema evolution is additive. An older column is historical evidence and
    # may still be referenced by the operator-owned mapping even when a newer
    # adapter batch omits it.
    table.columns = [*existing, *added]
    return True


def _feed_table(
    session: Session, *, project_id: uuid.UUID, feed: PositionalFeed
) -> DataTable | None:
    return session.exec(
        select(DataTable)
        .where(col(DataTable.project_id) == project_id)
        .where(col(DataTable.source_path) == feed.source)
        .where(col(DataTable.archived_at).is_(None))
    ).first()


def active_mapping(session: Session, table: DataTable) -> TabularOntologyMapping | None:
    """The table's active ontology mapping, newest version first."""

    return session.exec(
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.datatable_id) == table.id)
        .where(col(TabularOntologyMapping.status) == "active")
        .order_by(col(TabularOntologyMapping.version).desc())
    ).first()


def _create_feed_mapping(
    session: Session,
    *,
    table: DataTable,
    project: Project,
    actor_id: uuid.UUID | None,
    feed: PositionalFeed,
) -> TabularOntologyMapping:
    config = _feed_mapping_config(feed)
    ensure_claim_namespaces(
        session,
        tenant_id=project.tenant_id,
        identity_resolution=feed.identity_resolution,
        description=f"{feed.entity_display_name} key from {feed.table_display_name}.",
    )
    return create_manual_tabular_mapping(
        session,
        datatable=table,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=actor_id,
        mapping_config=config,
        title=feed.mapping_title,
        proposed_by="system",
    )


def _batch_key(frame: pd.DataFrame, feed: PositionalFeed) -> str:
    """Content-addressed, not key-addressed.

    Hashing only the key columns would treat a corrected position at an
    already-seen timestamp as a replay and silently drop it. Hashing the whole
    sorted frame means a genuine correction is a new commit while an actual
    resend stays idempotent.
    """

    ordered = frame.sort_values(by=list(feed.fix_key)).astype(str)
    canonical = "\n".join(
        "|".join(row[column] for column in ordered.columns) for _, row in ordered.iterrows()
    )
    return f"{feed.projection_trigger_kind}:{hashlib.sha256(canonical.encode()).hexdigest()}"


def utc(value: datetime) -> datetime:
    """Normalise to UTC. Shared because every feed needs it identically."""

    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


__all__ = [
    "active_mapping",
    "PositionalFeed",
    "PositionalBatchResult",
    "append_observations",
    "apply_observation_rows",
    "ObservationMaterializationFailed",
    "ingest_positional_observations",
    "ensure_feed_type",
    "utc",
]
