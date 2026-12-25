"""Current domain admission and opaque evidence for streamed record archives."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import inspect
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.asset_capability import verify_asset_capability, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import verify_project_access
from backend.core.authz.memo import authz_memo_scope
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
)
from backend.models.access.users import User
from backend.modules.assets import AssetKind, model_for
from backend.modules.permissions.data_access.operation_requirements import admitted_tuple_evidence

_CAPABILITIES = {
    AssetKind.CONVERSATION: "agent.use",
    AssetKind.ONTOLOGY_OPERATION: "operation.run.read",
    AssetKind.NETWORK_GRAPH_PROJECTION: "ontology.build.read",
    AssetKind.MODEL_STUDIO: "model.read",
    AssetKind.MODEL: "model.read",
    AssetKind.ENTITY: "ontology.data.read",
    AssetKind.RELATIONSHIP: "ontology.data.read",
    # Inputs a model run read; its stored outputs derive from them.
    AssetKind.DATATABLE: "asset.read.content",
    AssetKind.VIDEO: "asset.read.content",
    AssetKind.FILE: "asset.read.content",
}


class ArchiveAccess:
    """Recheck every emitted source before an archive can be published."""

    def __init__(
        self,
        session: Session,
        project: uuid.UUID,
        user: AuthUser,
        *,
        extra_capabilities: tuple[str, ...] = (),
    ) -> None:
        self.session, self.project, self.user = session, project, user
        self.extra_capabilities = extra_capabilities
        self.references: set[tuple[AssetKind, uuid.UUID]] = set()
        self.tuple_ids: set[uuid.UUID] = set()
        self._loaded: dict[tuple[AssetKind, uuid.UUID], Any] = {}

    def load(self, kind: AssetKind, identity: uuid.UUID) -> Any:
        project = verify_project_access(
            self.session, self.project, self.user, capability="asset.read.content"
        )
        verify_project_export_controls(
            self.session,
            self.project,
            user=self.user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        capability = _CAPABILITIES[kind]
        verify_project_capability(self.session, self.project, self.user, capability)
        if kind == AssetKind.MODEL_STUDIO:
            if identity != project.id:
                raise HTTPException(404, "Item not found")
            row: Any = project
        elif kind == AssetKind.ONTOLOGY_OPERATION:
            from backend.api.ontology.operation_subjects import enforce_operation_run_subject
            from backend.modules.ontology.operations.run_scope import load_operation_run

            row = load_operation_run(self.session, identity, project_id=self.project)
            if row is None:
                raise HTTPException(404, "Item not found")
            enforce_operation_run_subject(self.session, run=row, operation="export")
        else:
            row = visible_scoped_row_or_none(self.session, model_for(kind), identity)
        if (
            row is None
            or (kind != AssetKind.MODEL_STUDIO and row.project_id != self.project)
            or row.tenant_id != project.tenant_id
        ):
            raise HTTPException(404, "Item not found")
        if kind == AssetKind.CONVERSATION and str(row.user_id) != self.user.user_id:
            raise HTTPException(404, "Item not found")
        if kind in (AssetKind.ENTITY, AssetKind.RELATIONSHIP):
            from backend.modules.library.transfers.admission import require_complete_record

            require_complete_record(self.session, self.project, kind, row.id)
        if kind != AssetKind.MODEL_STUDIO:
            verify_asset_capability(
                self.session,
                project_id=self.project,
                asset_kind=kind,
                asset_id=identity,
                user=self.user,
                required_capability=capability,
            )
            try:
                self.tuple_ids.update(
                    admitted_tuple_evidence(self.session, self.project, kind, identity, "export")
                )
            except DBAPIError as exc:
                if getattr(exc.orig, "pgcode", None) != "42501":
                    raise
                raise HTTPException(403, "This item's complete export is unavailable") from exc
        self.references.add((kind, identity))
        self._loaded[kind, identity] = row
        return row

    def finish(self) -> dict[str, Any]:
        # Refresh ORM identity-map rows as well as the live policy checks. A
        # long stream must not publish after a source moved or was withdrawn.
        for row in self._loaded.values():
            if not inspect(row).persistent:
                raise HTTPException(409, "An archive source changed during its export")
            if self.session.is_modified(row):
                raise ValueError("An archive source has uncommitted changes")
            self.session.expire(row)
        self.session.flush()
        # Share the caller's transaction without its ORM identity map or the
        # request's authority memo. Closing this session cannot roll back or
        # commit the caller's work.
        with (
            Session(self.session.connection(), join_transaction_mode="rollback_only") as current,
            authz_memo_scope(),
        ):
            live = self.user
            if self.user.principal_kind == "user":
                account = current.get(User, uuid.UUID(self.user.user_id))
                if (
                    account is None
                    or not account.is_active
                    or account.tenant_id != self.user.tenant_id
                ):
                    raise HTTPException(404, "Item not found")
                live = self.user.model_copy(
                    update={
                        "is_admin": bool(account.is_admin) and self.user.is_admin,
                        "key_owner_is_admin": bool(account.is_admin)
                        and self.user.key_owner_is_admin,
                    }
                )
            fresh = ArchiveAccess(current, self.project, live)
            for capability in self.extra_capabilities:
                verify_project_capability(current, self.project, live, capability)
            for kind, identity in sorted(self.references, key=lambda ref: (ref[0].value, ref[1])):
                fresh.load(kind, identity)
            self.tuple_ids.update(fresh.tuple_ids)
        return {
            "tuple_ids": sorted(map(str, self.tuple_ids)),
            "references": [
                {"type": kind.value, "id": str(identity)}
                for kind, identity in sorted(
                    self.references, key=lambda ref: (ref[0].value, ref[1])
                )
            ],
        }
