"""Approval workflow for tabular ontology mapping proposals."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.models.base import utcnow
from backend.models.knowledge.entity_type_definitions import STRATA, EntityTypeDefinition
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping, TabularOntologyProposal
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.entity_types import (
    DuplicateNameError,
    InvalidPropertyError,
    create_type_definition,
)
from backend.modules.ontology.semantic_fact_lift.contracts import (
    SemanticFactLiftConfigError,
    compile_semantic_fact_lift_specs,
)
from backend.modules.ontology.tabular_mapping.approval.relationships import (
    _ensure_relationship_types_for_proposal,
)
from backend.modules.ontology.tabular_mapping.approval.versions import (
    inherited_operator_settings,
    next_mapping_version,
)
from backend.modules.ontology.tabular_mapping.approval.versions import (
    supersede as _supersede,
)
from backend.modules.ontology.tabular_mapping.common import (
    _NAME_RE,
    MappingValidation,
    MappingValidationError,
    _is_lodge_metadata_column,
    _tenant_filter,
    normalized_row_filter,
    schema_fingerprint,
)
from backend.modules.ontology.tabular_mapping.identifiers.namespaces import (
    register_mapping_claim_namespaces,
)
from backend.modules.ontology.tabular_mapping.replacement import validate_mapping_replacement
from backend.modules.ontology.tabular_mapping.validation.core import (
    validate_tabular_ontology_mapping,
)
from backend.modules.ontology.tabular_mapping.validation.identity_quality import (
    varying_columns_by_identity,
)

# Map mapping_config property_mappings.type values onto the
# EntityTypeDefinition property type enum (PROPERTY_TYPES). The
# proposer's _ALLOWED_PROPERTY_TYPES adds ``datetime``, which the
# entity-type library names ``date``.
_PROPERTY_TYPE_MAP_TO_DEFINITION: dict[str, str] = {
    "string": "string",
    "number": "number",
    "boolean": "boolean",
    "date": "date",
    "datetime": "date",
    # A json column materializes the decoded object, so its property is
    # declared json: declared "string", every later write of that same
    # object through an action or the API is refused.
    "json": "json",
    # Carried through rather than collapsed: a geo binding requires the
    # property it names to be geometry-typed, so auto-creating it as "string"
    # would leave the type declarable but never placeable.
    "geometry": "geometry",
}


def _validate_mapping_identifiers_before_autocreate(mapping_config: dict[str, Any]) -> None:
    """Reject invalid identifiers before approval creates project registry rows.

    The full mapping validator runs after entity/relationship
    auto-create because it intentionally requires those registry rows
    to exist. This preflight catches malformed mapping-config
    identifiers first so a bad property like ``_lodge_document_title``
    returns a precise mapping error without attempting to create an
    entity type definition from invalid properties.
    """
    entity_type = str(mapping_config.get("entity_type") or "").strip()
    if not _NAME_RE.match(entity_type):
        raise MappingValidationError(
            f"entity_type {entity_type!r} must be lowercase snake_case and at most 64 chars."
        )
    raw_props = mapping_config.get("property_mappings") or []
    if not isinstance(raw_props, list):
        raise MappingValidationError("property_mappings must be a list.")
    for idx, item in enumerate(raw_props):
        if not isinstance(item, dict):
            raise MappingValidationError(f"property_mappings[{idx}] must be an object.")
        prop = str(item.get("property") or "").strip()
        column = str(item.get("column") or "").strip()
        if not _NAME_RE.match(prop):
            raise MappingValidationError(
                f"property_mappings[{idx}].property {prop!r} must match {_NAME_RE.pattern}."
            )
        if _is_lodge_metadata_column(column):
            raise MappingValidationError(
                f"property_mappings[{idx}].column {column!r} is Lodge metadata; "
                "choose a source data column instead."
            )
    raw_relationships = mapping_config.get("relationship_mappings") or []
    if not isinstance(raw_relationships, list):
        raise MappingValidationError("relationship_mappings must be a list.")
    for idx, item in enumerate(raw_relationships):
        if not isinstance(item, dict):
            raise MappingValidationError(f"relationship_mappings[{idx}] must be an object.")
        rel_type = str(item.get("relationship_type") or "").strip()
        if rel_type and not _NAME_RE.match(rel_type):
            raise MappingValidationError(
                f"relationship_mappings[{idx}].relationship_type {rel_type!r} "
                f"must match {_NAME_RE.pattern}."
            )
    try:
        compile_semantic_fact_lift_specs(
            mapping_config,
            default_fact_entity_type=entity_type,
        )
    except SemanticFactLiftConfigError as exc:
        raise MappingValidationError(str(exc)) from exc


def _ensure_entity_type_for_proposal(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    mapping_config: dict[str, Any],
    actor_id: uuid.UUID | None,
) -> None:
    """Create the proposal's entity type in the project registry if it doesn't exist.

    Approval is the moment the operator explicitly endorses the
    LLM/rule proposal as a real entity type. Without this auto-create
    they'd have to copy-paste the proposed name + properties into the
    Entity Types admin page first, which defeats the point of having
    a proposer at all -- the proposal IS a complete entity-type
    definition derivable from ``mapping_config``.

    The materializer's strict ``_entity_type_exists`` check is left
    intact so a re-materialization never silently resurrects a type
    the operator deliberately deleted -- only the explicit approve
    action creates. If a row with this name exists but was deprecated,
    treat it as missing and undeprecate when we reuse: approval is
    the operator's signal that the type is wanted again.
    """
    name = str(mapping_config.get("entity_type") or "").strip()
    if not name:
        return
    # Match the materializer's _entity_type_exists filter so a
    # deprecated row doesn't short-circuit this helper into a no-op
    # while the validator that runs next rejects "does not exist".
    live_stmt = (
        select(EntityTypeDefinition.id)
        .where(col(EntityTypeDefinition.name) == name)
        .where(col(EntityTypeDefinition.deprecated_at).is_(None))
    )
    if tenant_id is None:
        live_stmt = live_stmt.where(col(EntityTypeDefinition.tenant_id).is_(None))
    else:
        live_stmt = live_stmt.where(col(EntityTypeDefinition.tenant_id) == tenant_id)
    live_stmt = live_stmt.where(col(EntityTypeDefinition.project_id) == project_id)
    if session.scalar(live_stmt) is not None:
        return
    # Creating a type is a modeling decision, and stratum is its most
    # consequential axis (operations only target operational objects;
    # world-view surfaces hide them). No silent default: the mapping
    # author declares it. A wrong default here used to surface weeks
    # later as "operation target must be an operational object".
    stratum = str(mapping_config.get("stratum") or "").strip()
    if not stratum:
        raise MappingValidationError(
            f"entity type {name!r} does not exist yet; declare its stratum in "
            "the mapping config so it can be created correctly: 'world' for "
            "real things resolution should deduplicate (people, venues, "
            "organizations), 'operational' for process objects that workflows "
            "create and operations act on (tasks, orders, campaigns)."
        )
    if stratum not in STRATA:
        raise MappingValidationError(
            f"stratum {stratum!r} is invalid; expected one of {sorted(STRATA)}."
        )
    display_name = (
        str(mapping_config.get("display_name") or "").strip() or name.replace("_", " ").title()
    )
    raw_properties = mapping_config.get("property_mappings")
    if not isinstance(raw_properties, list):
        raw_properties = []
    properties: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in raw_properties:
        if not isinstance(entry, dict):
            continue
        prop_name = str(entry.get("property") or "").strip()
        if not prop_name or prop_name in seen:
            continue
        raw_type = str(entry.get("type")).strip() if entry.get("type") else ""
        prop_type = _PROPERTY_TYPE_MAP_TO_DEFINITION.get(raw_type, "string")
        # A mapping's property_mappings are the columns it writes as one plain
        # value per record; its dated columns are time_series_properties.
        properties.append({"name": prop_name, "type": prop_type, "temporal": False})
        seen.add(prop_name)
    try:
        create_type_definition(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            name=name,
            display_name=display_name,
            properties=properties,
            stratum=stratum,
            description=(
                f"Auto-created from tabular ontology proposal for "
                f"{mapping_config.get('display_name') or name}."
            ),
            created_by=actor_id,
        )
    except DuplicateNameError:
        # A deprecated row exists with this name. Undeprecate it
        # rather than failing the approval -- the operator's intent
        # is clear from the click.
        deprecated_stmt = select(EntityTypeDefinition).where(col(EntityTypeDefinition.name) == name)
        if tenant_id is None:
            deprecated_stmt = deprecated_stmt.where(col(EntityTypeDefinition.tenant_id).is_(None))
        else:
            deprecated_stmt = deprecated_stmt.where(
                col(EntityTypeDefinition.tenant_id) == tenant_id
            )
        deprecated_stmt = deprecated_stmt.where(col(EntityTypeDefinition.project_id) == project_id)
        existing = session.scalar(deprecated_stmt)
        if existing is not None and existing.deprecated_at is not None:
            if existing.stratum != stratum:
                raise MappingValidationError(
                    f"entity type {name!r} exists (deprecated) with stratum "
                    f"{existing.stratum!r}; the mapping declares {stratum!r}. "
                    "Match the declaration or redefine the type first."
                )
            existing.deprecated_at = None
            session.add(existing)
            session.flush()
    except InvalidPropertyError as exc:
        raise MappingValidationError(f"cannot auto-create entity type {name!r}: {exc}") from exc


def _refuse_unstated_varying_columns(
    session: Session,
    *,
    datatable: DataTable,
    config: dict[str, Any],
    validation: MappingValidation,
) -> None:
    """A column that differs between rows of one record must say what it is.

    A ``row_per_entity`` mapping writes one value per record, so when several
    rows share an identity and disagree on a mapped column, the last row read
    silently replaces the rest and their history is lost. Only the mapping's
    author knows whether the column records a change over time (map it as a
    time series), whether only the newest matters (``latest_per_identity``),
    or whether one value is right and the differences are noise (``"temporal":
    false`` on that property mapping). Checked when a mapping is approved, not
    on every run, so a mapping already in use keeps materializing.
    """

    if validation.aggregation != "row_per_entity" or not validation.property_mappings:
        return
    stated_static = {
        str(item.get("column") or "").strip()
        for item in config.get("property_mappings") or []
        if isinstance(item, dict) and item.get("temporal") is False
    }
    columns = [
        mapping["column"]
        for mapping in validation.property_mappings
        if mapping["column"] not in stated_static
    ]
    varying = varying_columns_by_identity(
        session,
        datatable=datatable,
        identity_columns=validation.identity_columns,
        columns=sorted(set(columns)),
    )
    if not varying:
        return
    by_column = ", ".join(
        f"{column!r} ({count} record{'s' if count != 1 else ''})"
        for column, count in sorted(varying.items())
    )
    dated = [
        str(column.get("name"))
        for column in datatable.columns or []
        if isinstance(column, dict)
        and str(column.get("type") or "").lower() in {"date", "datetime", "timestamp"}
    ]
    time_hint = (
        f" The table has date columns that could date each row: {', '.join(map(repr, dated))}."
        if dated
        else ""
    )
    raise MappingValidationError(
        "Rows with the same identity "
        f"({', '.join(map(repr, validation.identity_columns))}) hold different values for "
        f"{by_column}. One value per record would keep only the last row read and lose "
        "the rest. Say which each column is: if it changes over time, map it in "
        "time_series_properties with the column that dates each row (aggregation "
        f"'time_series');{time_hint} if only the newest row matters, use aggregation "
        "'latest_per_identity' with a recency column; if one value per record is right, "
        'set "temporal": false on that property mapping.'
    )


def _carry_access_trust(
    session: Session,
    mapping: TabularOntologyMapping,
    retired: list[TabularOntologyMapping],
    actor_id: uuid.UUID | None,
) -> None:
    """Access rules that trusted the sheet before this change keep trusting it.

    Only when the person making the change could confirm the sheet for those
    rules themselves; otherwise the sheet waits for someone who can, and its
    records stay hidden until then.
    """
    if actor_id is None or not retired:
        return
    from backend.modules.permissions.data_access.grant_inputs import persisted_actor
    from backend.modules.permissions.data_access.revision_trust import carry_trust_forward

    try:
        actor = persisted_actor(session, mapping.project_id, actor_id)
    except PermissionError:
        return
    carry_trust_forward(
        session, mapping.project_id, actor, mapping.id, [item.id for item in retired]
    )


def approve_tabular_ontology_proposal(
    session: Session,
    *,
    proposal: TabularOntologyProposal,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    mapping_config: dict[str, Any] | None = None,
    allow_stale_schema: bool = False,
) -> TabularOntologyMapping:
    config = mapping_config or proposal.mapping_config
    _validate_mapping_identifiers_before_autocreate(config)
    _ensure_entity_type_for_proposal(
        session,
        tenant_id=tenant_id,
        project_id=datatable.project_id,
        mapping_config=config,
        actor_id=actor_id,
    )
    _ensure_relationship_types_for_proposal(
        session,
        tenant_id=tenant_id,
        project_id=datatable.project_id,
        mapping_config=config,
        actor_id=actor_id,
    )
    register_mapping_claim_namespaces(session, tenant_id=tenant_id, mapping_config=config)
    validation = validate_tabular_ontology_mapping(
        session,
        datatable=datatable,
        tenant_id=tenant_id,
        mapping_config=config,
        allow_stale_schema=allow_stale_schema,
    )
    _refuse_unstated_varying_columns(
        session, datatable=datatable, config=config, validation=validation
    )
    replaced = validate_mapping_replacement(
        session, config=config, datatable=datatable, tenant_id=tenant_id
    )
    retired: list[TabularOntologyMapping] = []
    if replaced is not None and replaced.status == "active":
        _supersede(session, replaced, actor_id=actor_id)
        retired.append(replaced)
    # Supersede previous active mappings only when they target the
    # same entity_type. The invariant is "at most one active mapping
    # per (datatable, entity_type)" -- this lets one DataTable produce
    # multiple entity types (e.g. Recruits + Colleges from one CBD
    # feed) without each new approval blowing away the others.
    new_entity_type = str(config.get("entity_type") or "").strip()
    # The sweep runs over everything VISIBLE in this scope, not only rows this
    # branch already owns. Restricted to own-scope rows it satisfied the write
    # guard but left Main's active mapping showing through the overlay beside
    # the branch's new one, so the invariant held on Main and nowhere else. A
    # Main mapping is superseded on its branch working copy; Main keeps its
    # own active mapping until the branch merges.
    active_stmt = (
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.datatable_id) == datatable.id)
        .where(col(TabularOntologyMapping.status) == "active")
        .where(branch_scope_clause(TabularOntologyMapping))
    )
    active_stmt = _tenant_filter(active_stmt, TabularOntologyMapping, tenant_id)
    new_row_filter = normalized_row_filter(config)
    for existing in session.scalars(active_stmt).all():
        existing_config = existing.mapping_config or {}
        existing_entity_type = str(existing_config.get("entity_type") or "").strip()
        if existing_entity_type != new_entity_type:
            continue
        # Two mappings that slice the same table into disjoint rows (an
        # offense and a defense line per team-game) both stay active; the
        # invariant is one active mapping per (datatable, entity_type,
        # row_filter).
        if normalized_row_filter(existing_config) != new_row_filter:
            continue
        _supersede(session, existing, actor_id=actor_id)
        retired.append(existing)
    # tabular_ontology_proposals is not a registered asset kind, so a working
    # copy of one could be neither hidden behind the read overlay nor resolved
    # back from its logical id: the branch would list the same proposal twice
    # and every lookup by the operator's id would still land on Main's row.
    # The branch's approval is already recorded by the branch-owned mapping it
    # produces, which carries proposal_id, so an inherited proposal keeps its
    # Main status until it is approved on Main.
    if proposal.project_branch_id == current_project_branch_id():
        proposal.status = "approved"
        proposal.mapping_config = config
        session.add(proposal)
    # Insert the new mapping with a savepoint + retry: two operators
    # racing approvals on different entity_types of the same DataTable
    # both compute version = max + 1 and would collide on the
    # (tenant_id, datatable_id, version) unique constraint. The unique
    # constraint protects correctness; the savepoint lets us retry the
    # version-and-insert without rolling back the supersede + proposal
    # updates we already staged. Pre-multi-mapping this race couldn't
    # happen (only one operator could approve per table at a time).
    mapping: TabularOntologyMapping
    last_exc: Exception | None = None
    for attempt in range(3):
        version = next_mapping_version(session, datatable_id=datatable.id, tenant_id=tenant_id)
        mapping = TabularOntologyMapping(
            tenant_id=tenant_id,
            project_id=proposal.project_id,
            project_branch_id=current_project_branch_id(),
            datatable_id=proposal.datatable_id,
            proposal_id=proposal.id,
            version=version,
            status="active",
            name=str(config.get("display_name") or proposal.title or datatable.display_name),
            schema_fingerprint=schema_fingerprint(datatable),
            mapping_config=config,
            approved_by=actor_id,
            approved_at=utcnow(),
            **inherited_operator_settings(retired),
        )
        savepoint = session.begin_nested()
        session.add(mapping)
        try:
            session.flush()
            savepoint.commit()
            last_exc = None
            break
        except IntegrityError as exc:
            savepoint.rollback()
            last_exc = exc
    if last_exc is not None:
        # Three concurrent approvers means something is structurally
        # wrong upstream; surface as a 500 rather than masking.
        raise last_exc
    if current_project_branch_id() is not None:
        from backend.modules.project_branches.branches import record_branch_change

        record_branch_change(
            session,
            project_id=proposal.project_id,
            tenant_id=tenant_id,
            resource_kind="tabular_ontology_mapping",
            resource_id=mapping.id,
            display_name=mapping.name,
            details={
                "datatable_id": mapping.datatable_id,
                "entity_type": mapping.mapping_config.get("entity_type"),
                "version": mapping.version,
            },
            actor_id=actor_id,
        )
    _carry_access_trust(session, mapping, retired, actor_id)
    publish_and_persist(
        session,
        build_domain_event(
            tenant_id=tenant_id,
            actor_id=actor_id,
            verb="ontology.tabular.mapping.approved",
            asset_kind=AssetKind.DATATABLE.value,
            asset_id=datatable.id,
            project_id=datatable.project_id,
            payload={"proposal_id": str(proposal.id), "mapping_id": str(mapping.id)},
        ),
    )
    return mapping
