"""Proposal assembly for tabular ontology mappings."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyProfile, TabularOntologyProposal
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.identity_resolution.types import (
    InvalidIdentityNamespaceError,
    normalize_namespace_name,
)
from backend.modules.ontology.tabular_mapping.common import (
    _display_name,
    _is_lodge_metadata_column,
    _ontology_source_column_names,
    _property_slug,
    _slug,
    is_headerless_export_column,
)
from backend.modules.ontology.tabular_mapping.identifiers.namespaces import (
    registered_namespace_names,
)
from backend.modules.ontology.tabular_mapping.profile import (
    _choose_identity,
    _choose_name_column,
    _existing_entity_type_names,
    _looks_like_timestamp,
)
from backend.modules.ontology.tabular_mapping.sources.clinicaltrials import (
    _clinicaltrials_gov_mapping_config,
)
from backend.modules.ontology.tabular_mapping.sources.openalex import _openalex_mapping_config
from backend.modules.ontology.tabular_mapping.sources.regulated import (
    _openfda_mapping_config,
    _sec_edgar_mapping_config,
    _wikidata_mapping_config,
    _yahoo_finance_mapping_config,
)
from backend.modules.ontology.tabular_mapping.validation.type_registry import (
    entity_type_stratum,
)


def _sanitized_identity_resolution(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    identity_resolution: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    """Drop LLM-proposed identifier claims whose namespace is unregistered.

    Returns the (possibly reduced) config and operator-readable warnings
    for every dropped claim so the review UI can surface what the model
    invented. Claim shapes that are not dicts pass through untouched so
    validation can report them precisely.
    """
    claims = identity_resolution.get("identifier_claims")
    if not isinstance(claims, list) or not claims:
        return identity_resolution, []
    known = registered_namespace_names(session, tenant_id=tenant_id)
    kept: list[Any] = []
    dropped: list[str] = []
    for item in claims:
        if not isinstance(item, dict):
            kept.append(item)
            continue
        raw_namespace = str(item.get("namespace") or "")
        try:
            namespace = normalize_namespace_name(raw_namespace)
        except InvalidIdentityNamespaceError:
            namespace = ""
        if namespace and namespace in known:
            kept.append(item)
            continue
        column = str(item.get("column") or item.get("source_column") or "")
        dropped.append(
            f"Dropped proposed identifier claim for column {column!r}: "
            f"{raw_namespace!r} is not a registered identity namespace."
        )
    sanitized = dict(identity_resolution)
    sanitized["identifier_claims"] = kept
    return sanitized, dropped


def _choose_latest_recency_column(
    profile: TabularOntologyProfile,
    *,
    datatable: DataTable,
    identity_columns: list[str],
) -> str | None:
    source_columns = set(_ontology_source_column_names(datatable))
    candidates = [
        "updated_at",
        "modified_at",
        "synced_at",
        "fetched_at",
        "captured_at",
        "emitted_at",
        "effective_time",
        "received_date",
        "receipt_date",
        "date",
        "timestamp",
        "datetime",
    ]
    for candidate in candidates:
        if candidate in source_columns and candidate not in identity_columns:
            return candidate
    for column in profile.column_profiles:
        name = str(column.get("name") or "")
        if name not in source_columns or name in identity_columns:
            continue
        if _looks_like_timestamp(column):
            return name
    return None


def generate_tabular_ontology_proposal(
    session: Session,
    *,
    datatable: DataTable,
    profile: TabularOntologyProfile,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    llm_config: dict[str, Any] | None = None,
    llm_fallback_reason: str | None = None,
    aggregation_default: str | None = None,
) -> TabularOntologyProposal:
    """Generate a proposal from compact profile facts.

    ``llm_config`` is an optional pre-computed mapping_config from the
    LLM proposer (see ``llm_proposer.propose_mapping_via_llm``). The
    LLM call must happen at the *handler* layer, not here, because
    this function is sync and the LLM call is async -- calling
    ``asyncio.run`` from a sync function inside an already-running
    FastAPI event loop raises ``RuntimeError: This event loop is
    already running``. The handler awaits the LLM proposer first,
    then passes its result (or None) here. None means "fall back to
    deterministic rules."

    ``aggregation_default`` is the source-side recommendation for the
    proposal's ``aggregation`` field -- typically read from the
    upstream connector's ``Source.DEFAULT_ENTITY_MODEL``. None means
    "no recommendation" and the proposal falls back to row_per_entity
    so existing call sites (which don't set this) keep producing
    byte-identical mapping_configs. The LLM proposer's emitted config
    can override via its own ``aggregation`` key; the resolution
    order is: llm_config["aggregation"] > aggregation_default >
    "row_per_entity".

    ``llm_fallback_reason`` is the operator-readable explanation
    surfaced when the LLM was attempted but produced no usable result
    (no agent configured, hallucinated column, JSON parse fail, etc.).
    Stored in ``proposal.proposal["llm_fallback_reason"]`` so the UI
    can render "AI fell back: <reason>" instead of silently
    downgrading to the rule-based output.
    """
    existing_names = _existing_entity_type_names(
        session,
        project_id=datatable.project_id,
        tenant_id=tenant_id,
    )
    source_config = None
    if llm_config is None:
        source_config = source_defined_tabular_mapping_config(
            session,
            datatable=datatable,
            profile=profile,
            tenant_id=tenant_id,
        )
    if llm_config is not None:
        entity_type = str(llm_config["entity_type"])
        identity_columns = [
            c
            for c in llm_config["identity_columns"]
            if isinstance(c, str) and not is_headerless_export_column(c)
        ]
        if not identity_columns:
            # The proposer picked only header-less export columns (row
            # indexes); fall back to the rule-based chooser, which ends
            # at the stable internal row id for genuinely ID-less data.
            identity_columns = _choose_identity(profile, datatable)
        name_column = llm_config["name_column"]
        property_mappings = list(llm_config["property_mappings"])
        relationship_mappings = list(llm_config.get("relationship_mappings") or [])
        semantic_fact_lifts = list(llm_config.get("semantic_fact_lifts") or [])
        name_template = str(llm_config.get("name_template") or "")
        display_name = str(llm_config.get("display_name") or _display_name(entity_type))
        latest_recency_column = llm_config.get("latest_recency_column")
        time_series_properties = list(llm_config.get("time_series_properties") or [])
    elif source_config is not None:
        entity_type = str(source_config["entity_type"])
        identity_columns = list(source_config["identity_columns"])
        name_column = source_config.get("name_column")
        property_mappings = list(source_config["property_mappings"])
        relationship_mappings = list(source_config.get("relationship_mappings") or [])
        semantic_fact_lifts = list(source_config.get("semantic_fact_lifts") or [])
        name_template = str(source_config.get("name_template") or "")
        display_name = str(source_config.get("display_name") or _display_name(entity_type))
        latest_recency_column = source_config.get("latest_recency_column")
        time_series_properties = list(source_config.get("time_series_properties") or [])
    else:
        entity_type = _slug(datatable.display_name or datatable.source_filename or "object")
        display_name = _display_name(entity_type)
        identity_columns = _choose_identity(profile, datatable)
        name_column = _choose_name_column(profile, identity_columns)
        name_template = ""
        property_mappings = []
        for column in profile.column_profiles:
            col_name = str(column["name"])
            if (
                col_name in identity_columns
                or col_name == name_column
                or _is_lodge_metadata_column(col_name)
            ):
                continue
            prop = _property_slug(col_name)
            property_mappings.append(
                {
                    "property": prop,
                    "column": col_name,
                    "type": str(column.get("property_type") or "string"),
                }
            )
        relationship_mappings = [
            {
                "relationship_type": r["relationship_type"],
                "source_columns": [r["source_column"]],
                "target_datatable_id": r["target_table_id"],
                "target_identity_columns": [r["target_column"]],
                "target_entity_type": _slug(str(r["target_display_name"])),
                "confidence": r["score"],
            }
            for r in profile.candidate_relationships
            if isinstance(r, dict)
        ]
        semantic_fact_lifts = []
        latest_recency_column = None
        time_series_properties = []
    confidence = 0.55
    warnings = list(profile.warnings or [])
    if entity_type in existing_names:
        confidence += 0.15
    else:
        warnings.append(
            f"Entity type {entity_type!r} is not in this project ontology registry yet."
        )
    if profile.candidate_keys:
        confidence += 0.2
    if relationship_mappings:
        confidence += 0.1
    if semantic_fact_lifts:
        confidence += 0.05
    if llm_config is not None:
        # An LLM proposal that survived strict validation already
        # demonstrated structural coherence (identity / name / property
        # columns all exist in the profile). Modest bump to differentiate
        # from a pure-rules proposal so the UI can render an "AI
        # suggested" badge if it wants -- doesn't blindly trust the LLM
        # over the rules' priors.
        confidence += 0.05
    confidence = min(confidence, 0.95)
    # Resolve aggregation in priority order: an LLM-proposed value
    # (when the LLM saw the schema and chose deliberately) wins; then
    # the connector-side default (CoinGecko declares "time_series",
    # arXiv declares "row_per_entity"); then the safe fallback. This
    # keeps single-call behaviour byte-identical for callers that
    # don't pass ``aggregation_default`` or use_llm.
    aggregation = "row_per_entity"
    if aggregation_default is not None:
        aggregation = aggregation_default
    if source_config is not None and source_config.get("aggregation"):
        aggregation = str(source_config["aggregation"])
    if llm_config is not None and llm_config.get("aggregation"):
        aggregation = str(llm_config["aggregation"])
    if aggregation == "latest_per_identity" and not latest_recency_column:
        latest_recency_column = _choose_latest_recency_column(
            profile,
            datatable=datatable,
            identity_columns=identity_columns,
        )
    # Explicit, operator-visible stratum (approval requires a declared
    # stratum for new types). An EXISTING type's registered stratum is
    # the only correct suggestion; "world" applies to new types, which
    # the operator edits if the table produces process objects.
    registered_stratum = entity_type_stratum(
        session,
        project_id=datatable.project_id,
        tenant_id=tenant_id,
        name=entity_type,
    )
    mapping_config = {
        "entity_type": entity_type,
        "display_name": display_name,
        "stratum": registered_stratum or "world",
        "identity_columns": identity_columns,
        "name_column": name_column,
        "property_mappings": property_mappings,
        "relationship_mappings": relationship_mappings,
        "semantic_fact_lifts": semantic_fact_lifts,
        "schema_fingerprint": profile.schema_fingerprint,
        "aggregation": aggregation,
    }
    source_or_llm_config = llm_config if llm_config is not None else source_config
    if isinstance(source_or_llm_config, dict):
        identity_resolution = source_or_llm_config.get("identity_resolution")
        if isinstance(identity_resolution, dict):
            if llm_config is not None:
                # LLM output is untrusted: drop hallucinated identifier
                # claims (unregistered namespaces) with a warning
                # instead of letting them fail validation later.
                identity_resolution, dropped_claim_warnings = _sanitized_identity_resolution(
                    session,
                    tenant_id=tenant_id,
                    identity_resolution=identity_resolution,
                )
                warnings.extend(dropped_claim_warnings)
            mapping_config["identity_resolution"] = identity_resolution
        if source_or_llm_config.get("allow_blank_identity_values") is True:
            mapping_config["allow_blank_identity_values"] = True
        property_provenance_mode = source_or_llm_config.get("property_provenance_mode")
        if property_provenance_mode is not None:
            mapping_config["property_provenance_mode"] = str(property_provenance_mode)
        profile_consolidation_mode = source_or_llm_config.get("profile_consolidation_mode")
        if profile_consolidation_mode is not None:
            mapping_config["profile_consolidation_mode"] = str(profile_consolidation_mode)
    if aggregation == "latest_per_identity" and latest_recency_column:
        mapping_config["latest_recency_column"] = str(latest_recency_column)
    if aggregation == "time_series" and time_series_properties:
        mapping_config["time_series_properties"] = time_series_properties
    if name_template:
        mapping_config["name_template"] = name_template
    proposal_payload: dict[str, Any] = {
        "summary": (
            f"Map {datatable.display_name!r} to ontology entity type "
            f"{entity_type!r} using {', '.join(identity_columns)} as identity."
        ),
        "entity_type_exists": entity_type in existing_names,
        # Tag the proposer that produced this so the UI can render an
        # "AI suggested" vs "rule based" badge -- helps reviewers
        # decide how much human oversight is warranted.
        "proposed_by": "llm" if llm_config is not None else "rules",
        "evidence": {
            "row_count": profile.row_count,
            "candidate_keys": profile.candidate_keys,
            "candidate_relationships": profile.candidate_relationships,
        },
    }
    # When the LLM was attempted but produced nothing usable, surface
    # the reason so an operator who configured an agent isn't left
    # wondering why they're seeing a rules-based proposal. Only set
    # when we actually fell back -- a successful LLM run leaves this
    # absent, and a rules-only request (use_llm=false) also leaves
    # it absent because nothing was attempted.
    if llm_config is None and llm_fallback_reason is not None:
        proposal_payload["llm_fallback_reason"] = llm_fallback_reason
    proposal = TabularOntologyProposal(
        tenant_id=tenant_id,
        project_id=datatable.project_id,
        datatable_id=datatable.id,
        profile_id=profile.id,
        status="draft",
        title=f"{datatable.display_name} ontology mapping",
        proposal=proposal_payload,
        mapping_config=mapping_config,
        confidence=confidence,
        warnings=warnings,
        created_by=actor_id,
    )
    session.add(proposal)
    session.flush()
    publish_and_persist(
        session,
        build_domain_event(
            tenant_id=tenant_id,
            actor_id=actor_id,
            verb="ontology.tabular.proposed",
            asset_kind=AssetKind.DATATABLE.value,
            asset_id=datatable.id,
            project_id=datatable.project_id,
            payload={"proposal_id": str(proposal.id), "confidence": confidence},
        ),
    )
    return proposal


def source_defined_tabular_mapping_config(
    session: Session,
    *,
    datatable: DataTable,
    profile: TabularOntologyProfile,
    tenant_id: uuid.UUID | None,
) -> dict[str, Any] | None:
    """Return the deterministic source-defined mapping config for a table, if any."""

    source_config = _clinicaltrials_gov_mapping_config(
        session,
        datatable=datatable,
        profile=profile,
        tenant_id=tenant_id,
    )
    if source_config is not None:
        return source_config
    source_config = _openalex_mapping_config(
        session,
        datatable=datatable,
        profile=profile,
        tenant_id=tenant_id,
    )
    if source_config is not None:
        return source_config
    source_config = _openfda_mapping_config(datatable=datatable, profile=profile)
    if source_config is not None:
        return source_config
    source_config = _wikidata_mapping_config(datatable=datatable, profile=profile)
    if source_config is not None:
        return source_config
    source_config = _sec_edgar_mapping_config(datatable=datatable, profile=profile)
    if source_config is not None:
        return source_config
    return _yahoo_finance_mapping_config(datatable=datatable, profile=profile)
