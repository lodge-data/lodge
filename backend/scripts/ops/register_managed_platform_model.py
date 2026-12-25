"""Register a verified Lodge platform model in a project's governed registry."""

from __future__ import annotations

import argparse
import json
import uuid
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Iterator

from sqlmodel import Session, col, select

from backend.app_database import engine
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelAsset
from backend.models.modeling.serving import ModelDeployment
from backend.models.projects.projects import Project
from backend.models.registry import register_models
from backend.modules.modeling.managed_imports import (
    ManagedModelImport,
    import_managed_model,
)
from backend.modules.modeling.managed_versions import (
    MAX_SPEC_BYTES,
    authorize_registration,
    register_managed_version,
)
from backend.modules.object_storage import get_object_storage
from backend.workers.model_deployments import dispatch_model_deployment


def _canonical_json(value: dict[str, object]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _persist_managed_evidence(spec: ManagedModelImport) -> None:
    """Persist immutable registration evidence in the active tenant namespace."""

    storage = get_object_storage()
    for key, value in (
        (spec.manifest_key, spec.manifest),
        (spec.environment_lock_key, spec.environment_lock),
    ):
        payload = _canonical_json(value)
        if storage.exists(key):
            if storage.get(key) != payload:
                raise SystemExit(f"managed model evidence key already has different content: {key}")
            continue
        storage.put(key, payload, content_type="application/json")


@contextmanager
def _registration_scope(project: Project, actor: User) -> Iterator[None]:
    """The trusted operator names a persisted person; SQL rechecks that live identity."""
    with (
        tenant_scope(project.tenant_id),
        selected_branch_scope(None),
        principal_scope(
            AccessPrincipal(
                "user", str(actor.id), system_admin=actor.is_admin and actor.tenant_id is None
            )
        ),
    ):
        yield


def _register_managed_model(
    session: Session,
    *,
    project: Project,
    actor: User,
    spec: ManagedModelImport,
) -> tuple[ModelAsset, ModelDeployment]:
    """Import and enqueue one model under its verified project tenant."""

    with _registration_scope(project, actor):
        authorize_registration(session, project.id, actor.id)
        _persist_managed_evidence(spec)
        model = import_managed_model(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            actor_id=actor.id,
            spec=spec,
        )
        deployment = session.exec(
            select(ModelDeployment)
            .where(
                ModelDeployment.model_id == model.id,
                col(ModelDeployment.status).in_(["queued", "provisioning", "ready"]),
            )
            .order_by(col(ModelDeployment.created_at).desc())
        ).first()
        if deployment is None:
            raise SystemExit("managed model has no active deployment")
        session.commit()
        session.refresh(model)
        session.refresh(deployment)
        if deployment.status == "queued":
            dispatch_model_deployment(deployment.id)
    return model, deployment


def main() -> int:
    register_models()
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    parser.add_argument("--actor-email", required=True)
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument(
        "--model-id", type=uuid.UUID, help="Register a fresh version under this existing model"
    )
    parser.add_argument("--expected-model-version", type=int)
    parser.add_argument(
        "--channel", help="Unused staging channel; never the current serving channel"
    )
    parser.add_argument(
        "--spec-sha256", help="Raw byte SHA-256 from independently reviewed immutable source"
    )
    parser.add_argument(
        "--spec-source", help="Immutable source locator, including revision and path"
    )
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    fresh_options = [args.expected_model_version, args.channel, args.spec_sha256, args.spec_source]
    if args.model_id is not None and any(value is None for value in fresh_options):
        parser.error(
            "--model-id requires --expected-model-version, --channel, "
            "--spec-sha256 and --spec-source"
        )
    if args.model_id is None and any(value is not None for value in fresh_options):
        parser.error("fresh-version options require --model-id")
    if args.spec.stat().st_size > MAX_SPEC_BYTES:
        parser.error("managed specification exceeds 1 MiB")
    specification = args.spec.read_bytes()
    spec = ManagedModelImport.model_validate_json(specification)
    if not args.apply and args.model_id is None:
        print(json.dumps({"status": "validated", "name": spec.name, "version": spec.version}))
        return 0
    with Session(engine) as session:
        project = session.get(Project, args.project_id)
        if project is None:
            raise SystemExit("project not found")
        actor = session.exec(select(User).where(User.email == args.actor_email)).one_or_none()
        if actor is None:
            raise SystemExit("actor not found")
        if args.model_id is not None:
            with _registration_scope(project, actor):
                result = register_managed_version(
                    session,
                    project_id=project.id,
                    model_id=args.model_id,
                    actor_id=actor.id,
                    specification=specification,
                    specification_sha256=args.spec_sha256,
                    specification_source=args.spec_source,
                    expected_version=args.expected_model_version,
                    channel=args.channel,
                    dry_run=not args.apply,
                )
                if args.apply:
                    session.commit()
                else:
                    session.rollback()
                print(
                    json.dumps(
                        {"status": "registered" if args.apply else "validated", **asdict(result)},
                        default=str,
                    )
                )
            return 0
        model, deployment = _register_managed_model(
            session,
            project=project,
            actor=actor,
            spec=spec,
        )
        print(
            json.dumps(
                {
                    "status": "registered",
                    "model_id": str(model.id),
                    "name": model.name,
                    "deployment_id": str(deployment.id),
                    "deployment_status": deployment.status,
                }
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
