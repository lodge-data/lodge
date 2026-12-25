"""DataTable ontology contract compiler."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.batch_context import OntologyContractBatchContext
from backend.modules.ontology.asset_contracts.not_set_up import (
    UNMAPPED_TABLE_REASON,
    is_not_set_up,
)
from backend.modules.ontology.asset_contracts.resolution import (
    _enabled_relationship_type_ids_for_entities,
    _operational_entity_types,
    _relationship_component,
    _resolution_components,
    _resolution_contracts_for_entity_types,
)
from backend.modules.ontology.asset_contracts.types import (
    CONTRACT_MODE_DISABLED,
    CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
    CONTRACT_MODE_ENTITIES_ONLY,
    ENTITY_RESOLUTION_CONTRACT_WILDCARD,
    TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS,
    TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY,
    OntologyAssetContract,
    OntologyContractComponent,
    OntologyContractMode,
)
from backend.modules.ontology.asset_contracts.utils import (
    _is_deactivated_unreadable_mapping,
    _project_tenant_filter,
)
from backend.modules.ontology.identity_resolution.source_contracts.source_contracts import (
    compile_tabular_source_identity_contract,
)
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError
from backend.modules.ontology.tabular_mapping.sources.health_constants import (
    SOURCE_HEALTH_METADATA_KEY,
)


def is_unmapped_datatable(contract: OntologyAssetContract) -> bool:
    """True when the only thing a table's contract lacks is a first mapping."""
    return contract.source_asset_kind == AssetKind.DATATABLE.value and is_not_set_up(
        contract.source_asset_kind, contract.blocking_errors
    )


def _compile_datatable_contract(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    source_asset_id: uuid.UUID,
    target_asset_key: str,
    requested_mode: OntologyContractMode | None,
    projection_policy_row: OntologyProjectionPolicy | None,
    batch_context: OntologyContractBatchContext | None = None,
) -> OntologyAssetContract:
    from backend.modules.ontology.tabular_mapping import schema_fingerprint
    from backend.modules.ontology.tabular_mapping.materialization.schema_repair import (
        mapping_pinned_to,
        schema_drift_is_compatible,
    )

    table = (
        batch_context.datatable(source_asset_id)
        if batch_context is not None
        else session.get(DataTable, source_asset_id)
    )
    current_schema = schema_fingerprint(table) if table is not None else None
    mappings = (
        batch_context.active_mappings_for_datatable(source_asset_id)
        if batch_context is not None
        else _active_mappings_for_datatable(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            datatable_id=source_asset_id,
        )
    )
    # A compatible drift (every column the mapping reads is still there) is not
    # stale: the run re-pins it before it validates. See schema_repair.
    stale_mappings = [
        mapping
        for mapping in mappings
        if table is None
        or current_schema is None
        or not (
            mapping_pinned_to(mapping, current_schema)
            or schema_drift_is_compatible(
                session, mapping=mapping, datatable=table, tenant_id=tenant_id
            )
        )
    ]
    unreadable_inactive_mapping = (
        batch_context.latest_unreadable_inactive_mapping(source_asset_id)
        if batch_context is not None
        else _latest_unreadable_inactive_mapping_for_datatable(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            datatable_id=source_asset_id,
        )
    )
    agent_rows_enabled = _tabular_agent_rows_enabled(projection_policy_row)
    agent_entity_types = _tabular_agent_entity_types(projection_policy_row)
    agent_rows_ready = agent_rows_enabled and (
        batch_context.has_active_agent if batch_context is not None else _has_active_agent(session)
    )
    entity_types = tuple(
        sorted(
            {_mapping_entity_type(mapping) for mapping in mappings if _mapping_entity_type(mapping)}
            | set(agent_entity_types)
        )
    )
    explicit_relationship_projectors = tuple(
        f"tabular_relationship:{mapping.id}"
        for mapping in mappings
        if (mapping.mapping_config or {}).get("relationship_mappings")
        or (mapping.mapping_config or {}).get("semantic_fact_lifts")
    )
    if project_id is None:
        inferred_relationship_types: tuple[uuid.UUID, ...] = ()
    elif batch_context is not None:
        inferred_relationship_types = batch_context.enabled_relationship_type_ids_for_entities(
            entity_types=entity_types,
        )
    else:
        inferred_relationship_types = _enabled_relationship_type_ids_for_entities(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_types=entity_types,
        )
    mode = requested_mode or (
        CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS
        if explicit_relationship_projectors or inferred_relationship_types
        else CONTRACT_MODE_ENTITIES_ONLY
    )
    components: list[OntologyContractComponent] = []
    entity_projection_configured = bool(mappings) or agent_rows_ready
    if requested_mode == CONTRACT_MODE_DISABLED:
        return _disabled_datatable_contract(
            source_asset_id=source_asset_id,
            target_asset_key=target_asset_key,
            reason="Ontology projection is disabled by this DataTable's ontology contract.",
        )
    if (
        table is not None
        and not entity_projection_configured
        and not agent_rows_enabled
        and _is_sql_execution_output(table)
    ):
        return _disabled_datatable_contract(
            source_asset_id=source_asset_id,
            target_asset_key=target_asset_key,
            reason=(
                "Ontology projection is disabled for unmapped SQL execution outputs. "
                "Add an approved ontology mapping or row-agent policy to project this table."
            ),
        )
    if table is None:
        components.append(
            OntologyContractComponent(
                key="entity_projection_config",
                required=True,
                status="missing",
                reason="DataTable is missing or no longer available.",
            )
        )
    elif agent_rows_enabled and not agent_rows_ready:
        components.append(
            OntologyContractComponent(
                key="entity_projection_config",
                required=True,
                status="missing",
                reason="Row-agent entity extraction requires an active agent model.",
            )
        )
    elif not entity_projection_configured:
        if unreadable_inactive_mapping is not None:
            source_health = (unreadable_inactive_mapping.mapping_config or {}).get(
                SOURCE_HEALTH_METADATA_KEY
            ) or {}
            reason = str(source_health.get("reason") or "").strip()
            components.append(
                OntologyContractComponent(
                    key="entity_projection_config",
                    required=True,
                    status="blocked",
                    reason=(
                        "The latest tabular ontology mapping was deactivated because "
                        f"the DataTable source is unreadable: {reason}"
                        if reason
                        else (
                            "The latest tabular ontology mapping was deactivated because "
                            "the DataTable source is unreadable."
                        )
                    ),
                )
            )
        else:
            components.append(
                OntologyContractComponent(
                    key="entity_projection_config",
                    required=True,
                    status="missing",
                    reason=UNMAPPED_TABLE_REASON,
                )
            )
    elif stale_mappings:
        components.append(
            OntologyContractComponent(
                key="entity_projection_config",
                required=True,
                status="stale",
                reason=(
                    f"{len(stale_mappings)} active tabular ontology mapping"
                    f"{'' if len(stale_mappings) == 1 else 's'} "
                    f"{'was' if len(stale_mappings) == 1 else 'were'} "
                    "approved against an older table schema. Refresh the profile "
                    "and approve a current mapping before materialization."
                ),
            )
        )
    else:
        configured_parts: list[str] = []
        if mappings:
            configured_parts.append(f"{len(mappings)} active tabular ontology mapping(s)")
        if agent_rows_enabled:
            configured_parts.append("row-agent entity extraction")
        components.append(
            OntologyContractComponent(
                key="entity_projection_config",
                required=True,
                status="configured",
                reason=f"{', '.join(configured_parts)} configured.",
            )
        )
    components.append(
        OntologyContractComponent(
            key="profile_consolidation",
            required=entity_projection_configured,
            status="configured" if entity_projection_configured else "disabled",
            reason=(
                "Profiles materialize after entity projection."
                if entity_projection_configured
                else "Profile consolidation is disabled until entity projection is configured."
            ),
        )
    )
    resolution_contracts = (
        batch_context.resolution_contracts_for_entity_types(entity_types)
        if batch_context is not None
        else _resolution_contracts_for_entity_types(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_types=entity_types,
        )
    )
    components.extend(
        _resolution_components(
            entity_types=entity_types,
            contracts=resolution_contracts,
            operational_types=(
                batch_context.operational_entity_types(entity_types)
                if batch_context is not None
                else _operational_entity_types(
                    session, tenant_id=tenant_id, project_id=project_id, entity_types=entity_types
                )
            ),
            source_identity_types=_source_identity_entity_types(
                [
                    mapping
                    for mapping in mappings
                    if mapping not in stale_mappings
                    and _mapping_entity_type(mapping) not in resolution_contracts
                ]
            ),
        )
    )
    components.append(
        _relationship_component(
            mode=mode,
            explicit_relationship_projectors=explicit_relationship_projectors,
            inferred_relationship_type_ids=inferred_relationship_types,
        )
    )
    components.append(
        OntologyContractComponent(
            key="stale_cleanup",
            required=entity_projection_configured,
            status="configured" if entity_projection_configured else "disabled",
            reason=(
                "Stale ontology contributions are cleaned up by the projection runner."
                if entity_projection_configured
                else "Cleanup is disabled until ontology projection is configured."
            ),
        )
    )
    return OntologyAssetContract(
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=source_asset_id,
        target_asset_key=target_asset_key,
        mode=mode,
        components=tuple(components),
        emitted_entity_types=entity_types,
        resolution_contracts=resolution_contracts,
        relationship_projectors=explicit_relationship_projectors,
        inferred_relationship_type_ids=inferred_relationship_types,
    )


def _source_identity_entity_types(
    mappings: list[TabularOntologyMapping],
) -> frozenset[str]:
    """Entity types whose mapping declares a valid source identity contract.

    The mapping's build writes that contract itself, so it need not exist
    before the first build. A mapping whose identity does not compile still
    needs a contract someone configures.
    """
    types: set[str] = set()
    for mapping in mappings:
        try:
            compiled = compile_tabular_source_identity_contract(
                mapping_config=dict(mapping.mapping_config or {}),
                mapping_id=mapping.id,
                datatable_id=mapping.datatable_id,
                schema_fingerprint=mapping.schema_fingerprint,
            )
        except InvalidResolutionContractError:
            continue
        if compiled is not None:
            # The raw name, as the contract's entity types are spelled.
            types.add(_mapping_entity_type(mapping))
    return frozenset(types)


def _mapping_entity_type(mapping: TabularOntologyMapping) -> str:
    return str((mapping.mapping_config or {}).get("entity_type") or "").strip()


def _disabled_datatable_contract(
    *,
    source_asset_id: uuid.UUID,
    target_asset_key: str,
    reason: str,
) -> OntologyAssetContract:
    return OntologyAssetContract(
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=source_asset_id,
        target_asset_key=target_asset_key,
        mode=CONTRACT_MODE_DISABLED,
        components=(
            OntologyContractComponent(
                key="ontology_policy",
                required=False,
                status="disabled",
                reason=reason,
            ),
        ),
    )


def _is_sql_execution_output(table: DataTable) -> bool:
    source = str(table.source_filename or table.source_path or "").strip()
    return source.startswith("exec_project_sql:")


def _tabular_agent_rows_enabled(row: OntologyProjectionPolicy | None) -> bool:
    if row is None or not row.enabled:
        return False
    metadata = row.metadata_json or {}
    return (
        str(metadata.get(TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY) or "")
        == TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS
    )


def _tabular_agent_entity_types(row: OntologyProjectionPolicy | None) -> tuple[str, ...]:
    if not _tabular_agent_rows_enabled(row):
        return ()
    if row is None:
        return ()
    metadata = row.metadata_json or {}
    raw = metadata.get("agent_entity_types")
    if isinstance(raw, list):
        values = tuple(
            sorted({value for item in raw if (value := str(item or "").strip().lower())})
        )
        if values:
            return values
    return (ENTITY_RESOLUTION_CONTRACT_WILDCARD,)


def _active_mappings_for_datatable(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    datatable_id: uuid.UUID,
) -> list[TabularOntologyMapping]:
    stmt = (
        select(TabularOntologyMapping)
        .where(TabularOntologyMapping.datatable_id == datatable_id)
        .where(TabularOntologyMapping.status == "active")
        .order_by(col(TabularOntologyMapping.version).desc(), col(TabularOntologyMapping.id))
    )
    if project_id is not None:
        stmt = stmt.where(TabularOntologyMapping.project_id == project_id)
    stmt = _project_tenant_filter(stmt, TabularOntologyMapping, tenant_id)
    return list(session.scalars(stmt).all())


def _latest_unreadable_inactive_mapping_for_datatable(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    datatable_id: uuid.UUID,
) -> TabularOntologyMapping | None:
    stmt = (
        select(TabularOntologyMapping)
        .where(TabularOntologyMapping.datatable_id == datatable_id)
        .where(TabularOntologyMapping.status != "active")
        .order_by(col(TabularOntologyMapping.version).desc(), col(TabularOntologyMapping.id))
    )
    if project_id is not None:
        stmt = stmt.where(TabularOntologyMapping.project_id == project_id)
    stmt = _project_tenant_filter(stmt, TabularOntologyMapping, tenant_id)
    for mapping in session.scalars(stmt).all():
        if _is_deactivated_unreadable_mapping(mapping):
            return mapping
    return None


def _has_active_agent(session: Session) -> bool:
    import backend.modules.ontology.asset_contracts.service as contract_surface

    return bool(contract_surface.has_active_agent(session))


__all__ = ["_compile_datatable_contract"]
