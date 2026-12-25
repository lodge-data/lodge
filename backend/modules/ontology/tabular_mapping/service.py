"""Compatibility facade for tabular ontology mapping services."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from typing import Any

import backend.modules.ontology.tabular_mapping.materialization.core as _materialization
import backend.modules.ontology.tabular_mapping.materialization.input_plan as _input_plan
from backend.core.ops.drain_lease import hold_drain_lease
from backend.core.tables.storage.tiered_read import open_row_stream as open_row_stream
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.entity_profiles.service import (
    materialize_entity_profiles_for_ids as materialize_entity_profiles_for_ids,
)
from backend.modules.ontology.tabular_mapping.approval.core import (
    approve_tabular_ontology_proposal,
)
from backend.modules.ontology.tabular_mapping.common import (
    TABULAR_ONTOLOGY_MATERIALIZATION_KIND,
    MappingValidation,
    MappingValidationError,
    TabularOntologyError,
    schema_fingerprint,
)
from backend.modules.ontology.tabular_mapping.common import (
    _ensure_same_tabular_scope as _ensure_same_tabular_scope,
)
from backend.modules.ontology.tabular_mapping.common import (
    _is_lodge_metadata_column as _is_lodge_metadata_column,
)
from backend.modules.ontology.tabular_mapping.common import (
    _slug as _slug,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_values as _identity_values,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _row_key as _row_key,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import FencedSideWrite
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)
from backend.modules.ontology.tabular_mapping.profile import (
    _candidate_keys as _candidate_keys,
)
from backend.modules.ontology.tabular_mapping.profile import (
    _choose_name_column as _choose_name_column,
)
from backend.modules.ontology.tabular_mapping.profile import (
    latest_tabular_profile,
    profile_datatable_for_ontology,
    relationship_discovery_was_skipped,
)
from backend.modules.ontology.tabular_mapping.proposals import (
    _existing_entity_type_names as _existing_entity_type_names,
)
from backend.modules.ontology.tabular_mapping.proposals import (
    generate_tabular_ontology_proposal,
)
from backend.modules.ontology.tabular_mapping.validation.core import (
    normalize_aggregation,
    validate_tabular_ontology_mapping,
)


def ensure_fresh_profile(
    session, *, datatable: DataTable, tenant_id, discover_relationships: bool = True
):
    """The table's latest profile, refreshed when the schema drifted.

    The single profile-refresh idiom shared by the admin proposal/mapping
    routes and the agent tabular controls so fingerprint handling cannot
    diverge between surfaces. ``discover_relationships`` is off when the
    caller brings its own mapping and never reads the candidates.
    """
    profile = latest_tabular_profile(session, datatable=datatable, tenant_id=tenant_id)
    if (
        profile is None
        or profile.schema_fingerprint != schema_fingerprint(datatable)
        or profile.source_transaction_id != datatable.live_transaction_id
        or (discover_relationships and relationship_discovery_was_skipped(profile))
    ):
        import pyarrow as pa

        try:
            profile = profile_datatable_for_ontology(
                session,
                datatable=datatable,
                tenant_id=tenant_id,
                discover_relationships=discover_relationships,
            )
        except pa.ArrowTypeError as exc:
            raise MappingValidationError(
                f"Table batches have incompatible column types: {exc}. "
                "Review the source column types before creating a mapping."
            ) from exc
    return profile


def create_manual_tabular_mapping(
    session,
    *,
    datatable: DataTable,
    project_id: uuid.UUID,
    tenant_id,
    actor_id: uuid.UUID | None,
    mapping_config: Mapping[str, Any],
    title: str,
    proposed_by: str,
):
    """Create + activate a mapping from an operator/agent-authored config.

    One shared sequence for every manual (non-rule-generated) mapping:
    stamp the current schema fingerprint, ensure a fresh profile, record
    a short proposal row for the audit trail, then reuse the normal
    approval path so entity/relationship type validation, versioning,
    and supersede behavior stay identical across the admin UI route and
    the agent control. Raises :class:`MappingValidationError` on any
    config problem; the caller maps that to its own error contract.
    """
    from backend.models.tables.tabular_ontology import TabularOntologyProposal
    from backend.modules.asset_graph.assets.tabular_ontology import (
        TABULAR_ONTOLOGY_PARTITION_SPEC,
    )
    from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key

    config = dict(mapping_config)
    config["schema_fingerprint"] = schema_fingerprint(datatable)
    # The operator or agent declared the relationships; a discovery pass over
    # every other project table would only cost time here.
    profile = ensure_fresh_profile(
        session, datatable=datatable, tenant_id=tenant_id, discover_relationships=False
    )
    proposal = TabularOntologyProposal(
        tenant_id=tenant_id,
        project_id=project_id,
        datatable_id=datatable.id,
        profile_id=profile.id,
        status="draft",
        title=title,
        proposal={
            "summary": f"{proposed_by.title()}-authored tabular ontology mapping.",
            "proposed_by": proposed_by,
        },
        mapping_config=config,
        confidence=1.0,
        warnings=[],
        created_by=actor_id,
    )
    session.add(proposal)
    session.flush()
    mapping = approve_tabular_ontology_proposal(
        session,
        proposal=proposal,
        datatable=datatable,
        tenant_id=tenant_id,
        actor_id=actor_id,
        mapping_config=config,
        allow_stale_schema=False,
    )
    add_partition_key(session, TABULAR_ONTOLOGY_PARTITION_SPEC, str(mapping.id))
    return mapping


def materialize_tabular_ontology_mapping(
    session: Any,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    allow_stale_schema: bool = False,
    include_inferred_relationships: bool = True,
    materialization_context: dict[str, Any] | None = None,
    projection_policy_id: str | None = None,
    projection_trigger_kind: str | None = None,
    projection_stage_statuses: Mapping[str, Any] | None = None,
    projection_skipped_stages: Mapping[str, str] | None = None,
    projection_metadata: Mapping[str, Any] | None = None,
    existing_run: TabularOntologyMaterializationRun | None = None,
    progress_callback: Callable[[str, int | None, int | None], None] | None = None,
    deferred_terminal_state: MaterializationTerminalState | None = None,
    phase_checkpoint: Callable[[], None] | None = None,
    fenced_side_write: FencedSideWrite | None = None,
    stage_timings_sec: dict[str, float] | None = None,
    materialization_started_at: float | None = None,
) -> TabularOntologyMaterializationRun:
    _input_plan.open_row_stream = open_row_stream
    _materialization.materialize_entity_profiles_for_ids = materialize_entity_profiles_for_ids
    # Materializing a large table runs for minutes; without a drain lease a
    # deploy landing mid-run SIGKILLs it and the operator sees a half-built
    # ontology with no explanation.
    with hold_drain_lease("materialize", label=f"mapping={mapping.id}"):
        return _materialization.materialize_tabular_ontology_mapping(
            session,
            mapping=mapping,
            datatable=datatable,
            tenant_id=tenant_id,
            actor_id=actor_id,
            allow_stale_schema=allow_stale_schema,
            include_inferred_relationships=include_inferred_relationships,
            materialization_context=materialization_context,
            projection_policy_id=projection_policy_id,
            projection_trigger_kind=projection_trigger_kind,
            projection_stage_statuses=projection_stage_statuses,
            projection_skipped_stages=projection_skipped_stages,
            projection_metadata=projection_metadata,
            existing_run=existing_run,
            progress_callback=progress_callback,
            deferred_terminal_state=deferred_terminal_state,
            phase_checkpoint=phase_checkpoint,
            fenced_side_write=fenced_side_write,
            stage_timings_sec=stage_timings_sec,
            materialization_started_at=materialization_started_at,
        )


__all__ = [
    "MappingValidation",
    "MappingValidationError",
    "TABULAR_ONTOLOGY_MATERIALIZATION_KIND",
    "TabularOntologyError",
    "approve_tabular_ontology_proposal",
    "generate_tabular_ontology_proposal",
    "latest_tabular_profile",
    "materialize_tabular_ontology_mapping",
    "normalize_aggregation",
    "profile_datatable_for_ontology",
    "schema_fingerprint",
    "validate_tabular_ontology_mapping",
]
