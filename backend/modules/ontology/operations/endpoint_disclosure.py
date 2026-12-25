"""Check foreign action parameters against the reader's current scope before disclosure."""

from __future__ import annotations

import uuid
from collections import defaultdict

from sqlmodel import Session

from backend.core.auth.api_key_origin import current_api_key_origin
from backend.core.ontology.cross_project import require_endpoint_reader
from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
)
from backend.modules.api_keys.merge_grant import keys_without_scope
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import ProjectionContractError
from backend.modules.permissions.data_access.record_admission import hidden_ids
from backend.modules.permissions.disclosure import is_public_disclosure, public_source_projects


def unreadable_endpoint_runs(session: Session, runs: list[OntologyOperationRun]) -> set[uuid.UUID]:
    denied: set[uuid.UUID] = set()
    groups: dict[tuple[uuid.UUID, uuid.UUID | None], dict[uuid.UUID, set[uuid.UUID]]] = defaultdict(
        dict
    )
    for run in runs:
        owners = (
            (run.policy_decision or {}).get("relationship_endpoint_scope", {}).get("owners", {})
        )
        for owner, names in owners.items():
            ids: set[uuid.UUID] = set()
            for name in names:
                value = (run.parameters or {}).get(name)
                if value is None:
                    continue
                try:
                    ids.update(
                        uuid.UUID(str(v)) for v in (value if isinstance(value, list) else [value])
                    )
                except ValueError:
                    denied.add(run.id)
            groups[uuid.UUID(owner), run.tenant_id][run.id] = ids
    for (owner_id, tenant_id), needed in groups.items():
        with owner_main_scope(owner_id, session):
            if (
                is_public_disclosure() and owner_id not in public_source_projects()
            ) or keys_without_scope(
                session,
                current_api_key_origin(),
                "read:entities",
                project_id=owner_id,
                tenant_id=tenant_id,
            ):
                denied.update(needed)
                continue
            try:
                require_endpoint_reader(session, owner_id, role="selected")
            except ProjectionContractError:
                denied.update(needed)
                continue
            missing = hidden_ids(session, owner_id, AssetKind.ENTITY, set().union(*needed.values()))
            denied.update(run_id for run_id, ids in needed.items() if ids & missing)
    return denied
