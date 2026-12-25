"""Exact source admission before pipeline content leaves Lodge."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.authz.memo import authz_memo_scope
from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.pipelines import ManagedPipelineDefinition, ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.actor_access import run_actor
from backend.modules.managed_pipelines.definitions.snapshots import definition_nodes_by_key
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.node_roles import (
    CONNECTOR_SYNC_JOB_ROLE,
    ONTOLOGY_ENTITIES_ROLE,
)
from backend.modules.managed_pipelines.runtime.snapshot_access import requires_snapshot
from backend.modules.managed_pipelines.typed_io.bindings import configured_upstream_node_keys

SOURCE_REFS = "source_refs"
_BATCH = 250
Ref = tuple[AssetKind, uuid.UUID]


def _is_sync_job_record(asset: Mapping[str, Any]) -> bool:
    """A connector step's ingestion-job entry is a control record, not content.

    The tables and documents the sync produced are listed beside it as their
    own asset references, and connector documents a function expands later are
    admitted in ``seal_function_inputs``. The job row itself discloses nothing.
    """
    return (
        asset.get("asset_kind") == "ingestion_job" and asset.get("role") == CONNECTOR_SYNC_JOB_ROLE
    )


def _references(asset: Mapping[str, Any]) -> Iterable[Ref]:
    kind, identity = asset.get("asset_kind"), asset.get("asset_id")
    if _is_sync_job_record(asset):
        return
    if identity is not None:
        try:
            yield AssetKind(str(kind)), uuid.UUID(str(identity))
        except (ValueError, TypeError) as exc:
            raise ManagedPipelineValidationError("An outbound source cannot be identified") from exc
    # Ontology query bundles are persisted primitive rows with a declared role.
    # Their entity ids remain exact evidence even for runs queued before this gate.
    if asset.get("role") == ONTOLOGY_ENTITIES_ROLE and "snapshot_access" not in asset:
        for row in asset.get("rows") or []:
            try:
                yield AssetKind.ENTITY, uuid.UUID(str(row["entity_id"]))
            except (KeyError, ValueError, TypeError) as exc:
                raise ManagedPipelineValidationError(
                    "An outbound record cannot be identified"
                ) from exc
    for reference in asset.get(SOURCE_REFS) or []:
        yield from _references(reference)


def source_references(session: Session, run: ManagedPipelineRun, node, run_nodes) -> list[dict]:
    """The selected node's persisted upstream graph, including intermediate inputs."""
    definition = session.get(ManagedPipelineDefinition, run.definition_id)
    if definition is None:
        raise ManagedPipelineValidationError("Pipeline definition is unavailable")
    definitions = definition_nodes_by_key(session, definition, run.definition_version)
    node_key = node.node_key
    definitions[node_key] = node
    pending, seen = [node_key], set()
    references: set[Ref] = set()
    snapshots = []
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        node = definitions.get(key)
        if node is None:
            raise ManagedPipelineValidationError("An outbound input step is unavailable")
        for asset in node.config.get("static_input_assets") or []:
            references.update(_references(asset))
        for asset in node.config.get("input_bindings") or []:
            references.update(_references({"asset_kind": "datatable", **asset}))
        if key != node_key:
            recorded = run_nodes.get(key)
            if recorded is None or recorded.run_id != run.id:
                raise ManagedPipelineValidationError("An outbound input belongs to another run")
            for asset in recorded.output_assets or []:
                from backend.modules.managed_pipelines.runtime.snapshot_access import (
                    snapshot_reference,
                )

                if requires_snapshot(asset):
                    snapshots.append(snapshot_reference(recorded, asset))
                references.update(_references(asset))
        pending.extend(configured_upstream_node_keys(node.config, node_key=key))
        pending.extend(
            str(item["node_key"]) for item in node.dependencies or [] if item.get("node_key")
        )
    return [
        {"asset_kind": kind.value, "asset_id": str(identity)}
        for kind, identity in sorted(references)
    ] + snapshots


def require_export_sources(
    session: Session, project: Project, run: ManagedPipelineRun, references: list[dict]
) -> None:
    """Opaque probes share the caller's transaction, including newly produced assets.

    These SECURITY DEFINER probes evaluate the stamped person independently of
    the connection's role. They return only requirement ids, so the system pool
    never becomes a content reader for the acting person.
    """
    actor = run_actor(session, project, run)
    from backend.models.access.users import User

    with (
        Session(session.connection(), join_transaction_mode="rollback_only") as current,
        authz_memo_scope(),
    ):
        account = current.get(User, actor)
        authz = resolve_project_authz(
            current, project.id, actor, is_admin=bool(account and account.is_admin)
        )
    if authz is None or not authz.can("asset.read.content"):
        raise ManagedPipelineValidationError("The pipeline's owner can no longer read its inputs")
    grouped: dict[AssetKind, set[uuid.UUID]] = defaultdict(set)
    for reference in references:
        for kind, identity in _references(reference):
            grouped[kind].add(identity)
    if grouped.keys() & {AssetKind.ENTITY, AssetKind.RELATIONSHIP} and not authz.can(
        "ontology.data.read"
    ):
        raise ManagedPipelineValidationError("The pipeline's owner can no longer read its inputs")
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(actor))):
        from backend.modules.managed_pipelines.runtime.snapshot_access import (
            require_snapshot_references,
        )

        require_snapshot_references(
            session,
            project.id,
            [reference for reference in references if "snapshot" in reference],
            operation="export",
        )
        try:
            with session.begin_nested():
                for kind, identities in grouped.items():
                    identifiers = sorted(identities)
                    function = (
                        "lodge_admitted_document_payload_evidence(:project,wanted,'export')"
                        if kind == AssetKind.DOCUMENT
                        else "lodge_admitted_tuple_evidence(:project,:kind,wanted,'export',NULL)"
                    )
                    for start in range(0, len(identifiers), _BATCH):
                        session.execute(
                            text(
                                f"SELECT wanted,ARRAY(SELECT {function}) FROM "
                                "unnest(CAST(:ids AS uuid[])) wanted"
                            ),
                            {
                                "project": project.id,
                                "kind": kind.value,
                                "ids": identifiers[start : start + _BATCH],
                            },
                        ).all()
        except DBAPIError as exc:
            if getattr(exc.orig, "pgcode", None) not in {"42501", "55000"}:
                raise
            raise ManagedPipelineValidationError(
                "The pipeline includes content you cannot export"
            ) from None


def require_effect_export(session: Session, effect) -> None:
    run = session.get(ManagedPipelineRun, effect.run_id)
    project = session.get(Project, effect.project_id)
    if run is None or project is None or run.project_id != project.id:
        raise ManagedPipelineValidationError("The pipeline's outbound source is unavailable")
    from backend.models.pipelines import ManagedPipelineRunNode
    from backend.modules.managed_pipelines.runtime.snapshot_access import (
        require_output_snapshot,
    )

    node = session.get(ManagedPipelineRunNode, effect.run_node_id)
    if node is None:
        raise ManagedPipelineValidationError("The outbound pipeline step is unavailable")
    actor = run_actor(session, project, run)
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(actor))):
        require_output_snapshot(session, node, effect.payload, operation="export")
    references = effect.payload.get(SOURCE_REFS)
    if references is None:
        from sqlmodel import select

        from backend.models.pipelines import ManagedPipelineRunNode

        nodes = {
            node.node_key: node
            for node in session.exec(
                select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == run.id)
            ).all()
        }
        current = next((node for node in nodes.values() if node.id == effect.run_node_id), None)
        if current is None:
            raise ManagedPipelineValidationError("The outbound pipeline step is unavailable")
        definition = session.get(ManagedPipelineDefinition, run.definition_id)
        if definition is None:
            raise ManagedPipelineValidationError("Pipeline definition is unavailable")
        definitions = definition_nodes_by_key(session, definition, run.definition_version)
        declared = definitions.get(current.node_key)
        if declared is None:
            raise ManagedPipelineValidationError("The outbound pipeline step is unavailable")
        references = source_references(session, run, declared, nodes)
    require_export_sources(session, project, run, references)
    from backend.modules.managed_pipelines.runtime.outbound_tables import require_table_exports

    require_table_exports(session, project, run, references)
