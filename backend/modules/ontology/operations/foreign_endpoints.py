"""Governed foreign parameters for creating a declared relationship."""

from __future__ import annotations

import uuid
from contextlib import nullcontext
from typing import NamedTuple

from sqlmodel import Session, col, select

from backend.core.auth.api_key_origin import current_api_key_origin
from backend.core.middleware.principal_context import get_access_principal
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.core.ontology.cross_project import projects_share_tenant, require_endpoint_reader
from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
)
from backend.models.projects.projects import Project
from backend.modules.api_keys.merge_grant import keys_without_scope
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.actor_access import actor_reader
from backend.modules.ontology.operations.authority import writing_actor_id
from backend.modules.ontology.operations.effects_parsing import _uuid_from_value
from backend.modules.ontology.operations.effects_refs import (
    _require_ref_size,
    is_multi_ref,
    resolve_effect_entities,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.projection.contract import ProjectionContractError
from backend.modules.permissions.data_access.record_admission import operation_denials
from backend.modules.permissions.disclosure import (
    is_public_disclosure,
    public_disclosure,
    public_source_projects,
)
from backend.modules.public_apps.sources import live_source_projects


def record_endpoint_scope(session: Session, run: OntologyOperationRun, operation_type) -> None:
    """Pin the parameter owners and publication at proposal time for later access checks."""
    from backend.modules.ontology.operations.effects_type_lookup import _active_relationship_type

    owners: dict[str, list[str]] = {}
    for effect in (operation_type.effect_schema or {}).get("effects", []):
        if effect.get("kind") != "create_relationship":
            continue
        definition = _active_relationship_type(
            session,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            name=effect["relationship_type"],
        )
        for side, owner in (
            ("from_ref", definition.from_type_project_id),
            ("to_ref", definition.to_type_project_id),
        ):
            if owner is None:
                continue
            refs = [effect[side]]
            if is_multi_ref(refs[0]):
                refs.extend(effect.get("exclude_refs", []))
            for ref in refs:
                kind, _, name = ref.partition(":")
                if kind not in {"param", "param_all"} or not name:
                    raise OperationValidationError(
                        "Select a record parameter for a cross-project relationship"
                    )
                names = owners.setdefault(str(owner), [])
                if name not in names:
                    names.append(name)
    if not owners:
        return
    principal = get_access_principal()
    publication = principal.viewer_publication_id if principal else None
    origin = (
        {"publication": str(publication) if publication else None}
        if is_public_disclosure()
        else {"native": True}
    )
    run.policy_decision = {
        **run.policy_decision,
        "relationship_endpoint_scope": {**origin, "owners": owners},
    }


class Endpoint(NamedTuple):
    id: uuid.UUID
    entity_type: str
    project_id: uuid.UUID


def foreign_endpoints(
    session: Session, run: OntologyOperationRun, owner: uuid.UUID, ref: str
) -> list[Endpoint]:
    refused = OperationValidationError("The selected relationship endpoint is unavailable")
    kind, _, name = ref.partition(":")
    if kind not in {"param", "param_all"} or not name:
        raise OperationValidationError("Select a record parameter for a cross-project relationship")
    value = (run.parameters or {}).get(name)
    values = ([] if value is None else value) if kind == "param_all" else [value]
    if not isinstance(values, list):
        raise OperationValidationError("The selected records must be a list")
    _require_ref_size(ref, len(values))
    ids = list(dict.fromkeys(_uuid_from_value(item, ref) for item in values))
    if not ids:
        return []
    actors = {run.proposed_by, writing_actor_id(run)}
    if None in actors or not projects_share_tenant(session, run.project_id, owner):
        raise refused
    keys = set(run.origin_api_key_ids or ()) | set(current_api_key_origin())
    if keys_without_scope(
        session, keys, "read:entities", project_id=owner, tenant_id=run.tenant_id
    ):
        raise refused
    scope = (run.policy_decision or {}).get("relationship_endpoint_scope", {})
    sources = None
    if name not in scope.get("owners", {}).get(str(owner), []):
        raise refused
    if not scope.get("native"):
        publication = scope.get("publication")
        if not publication:
            raise refused
        sources = live_source_projects(
            session,
            app_id=uuid.UUID(publication),
            project_id=run.project_id,
            tenant_id=run.tenant_id,
        )
        if owner not in sources:
            raise refused
    if is_public_disclosure() and owner not in public_source_projects():
        raise refused
    project = session.get(Project, owner)
    if project is None:
        raise refused
    by_id = {}
    with (
        owner_main_scope(owner, session),
        public_disclosure(sources) if sources is not None else nullcontext(),
    ):
        for actor in actors:
            if actor is None:
                raise refused
            with actor_reader(session, project, actor) as reader:
                user = reader.get(User, actor, populate_existing=True)
                if user is None or not user.is_active:
                    raise refused
                try:
                    require_endpoint_reader(reader, owner, role="selected")
                except ProjectionContractError as exc:
                    raise refused from exc
                rows = reader.exec(
                    select(Entity.id, Entity.entity_type).where(
                        Entity.project_id == owner,
                        Entity.tenant_id == run.tenant_id,
                        main_owned_clause(Entity),
                        col(Entity.id).in_(ids),
                        col(Entity.archived_at).is_(None),
                    )
                ).all()
                by_id = {identifier: Endpoint(identifier, typ, owner) for identifier, typ in rows}
                denied = operation_denials(reader, owner, AssetKind.ENTITY, ids, "read")
                if len(by_id) != len(ids) or any("" in fields for fields in denied.values()):
                    raise refused
    return [by_id[identifier] for identifier in ids]


def declared_endpoint_pairs(session, run, context, effect, definition):
    """Resolve the local side normally and the foreign side through its owner."""

    def members(side, owner):
        ref = effect.get(side)
        exclusions = effect.get("exclude_refs") if is_multi_ref(ref) else None
        if owner is None:
            return resolve_effect_entities(session, run, context, ref, exclusions)
        selected = foreign_endpoints(session, run, owner, str(ref))
        excluded = {
            record.id
            for item in (exclusions or [])
            for record in foreign_endpoints(session, run, owner, item)
        }
        return [record for record in selected if record.id not in excluded]

    sources = members("from_ref", definition.from_type_project_id)
    targets = members("to_ref", definition.to_type_project_id)
    return [(source, target) for source in sources for target in targets]
