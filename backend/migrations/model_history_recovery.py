"""Review retained model history against its exact sources during the access migration.

Recovered receipts record a review performed now, not an assertion that the old
execution captured access evidence. Runtime roles cannot create these reviews.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.pool import NullPool
from sqlmodel import Session

from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.db.urls import owner_database_url
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.migrations.history_scope_review import original_project_scope
from backend.models.access.users import User
from backend.models.file_asset import FileAsset
from backend.models.modeling.lifecycle import ModelAsset, ModelRun, ModelVersion
from backend.modules.modeling.snapshot_inputs import _table_evidence
from backend.modules.object_storage import get_object_storage, project_storage_scope


def run_recovery(*, report: Callable[[str], None]) -> dict[str, int]:
    owner = create_engine(owner_database_url(), poolclass=NullPool)
    runtime = create_engine(settings.database_url.replace("+asyncpg", ""), poolclass=NullPool)
    try:
        return recover_history(owner, runtime, report=report)
    finally:
        runtime.dispose()
        owner.dispose()


def command_definition() -> str:
    source = (Path(__file__).parent / "sql/0743_model_snapshot_commands.sql").read_text()
    replacements = {
        "input_runs uuid[]:='{}';": "input_runs uuid[]:='{}'; reviewed_runs uuid[]:='{}';",
        "input_runs:=input_runs||parent.input_runs;": "input_runs:=input_runs||parent.input_runs; "
        "reviewed_runs:=reviewed_runs||parent.reviewed_runs;",
        "sources,input_runs,read_tuples,export_tuples,captured_at)": (
            "sources,input_runs,read_tuples,export_tuples,captured_at,reviewed_runs)"
        ),
        "sources,input_runs,reads,exports,clock_timestamp())": (
            "sources,input_runs,reads,exports,clock_timestamp(),reviewed_runs)"
        ),
        "input_runs=EXCLUDED.input_runs,read_tuples=EXCLUDED.read_tuples": (
            "input_runs=EXCLUDED.input_runs,reviewed_runs=EXCLUDED.reviewed_runs,"
            "read_tuples=EXCLUDED.read_tuples"
        ),
        "'input_runs',captured.input_runs,'captured'": (
            "'input_runs',captured.input_runs,'reviewed_runs',captured.reviewed_runs,'captured'"
        ),
    }
    for old, new in replacements.items():
        if source.count(old) != 1:
            raise RuntimeError(f"Model access migration does not match canonical command: {old}")
        source = source.replace(old, new)
    return source


def _sources_and_parent(session: Session, row, kind: str) -> tuple[list[dict], tuple | None]:
    sources = [{"asset_kind": "model", "asset_id": str(row.model_id)}]
    if kind == "run":
        sources = session.scalar(
            text("SELECT lodge_private.model_run_sources(:id)"), {"id": row.id}
        )
        parent = ("version", row.source_model_version_id) if row.source_model_version_id else None
    else:
        bundle = (row.training_summary or {}).get("bundle", {})
        file_id = bundle.get("source_file_id")
        if file_id:
            source = session.get(FileAsset, uuid.UUID(file_id))
            if (
                source is None
                or source.project_id != row.project_id
                or source.tenant_id != row.tenant_id
                or source.content_hash != row.artifact_sha256
            ):
                raise ValueError("The original uploaded bundle does not match this version")
            sources.append({"asset_kind": "file", "asset_id": file_id})
        parent = (
            ("run", row.training_run_id)
            if row.training_run_id
            else (
                "version",
                uuid.UUID(bundle.get("base_version_id") or bundle["source_version_id"]),
            )
            if bundle.get("base_version_id") or bundle.get("source_version_id")
            else None
        )
        if (
            not parent
            and not file_id
            and not (row.training_summary or {}).get("managed_registration")
            and not _retained_managed_source(session, row)
            and not (
                row.source_kind == "uploaded_artifact"
                and _unrestricted_project(session, row.project_id)
            )
        ):
            raise ValueError("The version has no retained original source")
    return sources, parent


def _retained_managed_source(session: Session, version: ModelVersion) -> bool:
    """Verify a legacy external package against its independently saved version pins."""
    if version.source_kind != "managed_import":
        return False
    model = session.get(ModelAsset, version.model_id)
    specification = model.training_spec if model is not None else {}
    manifest = specification.get("manifest")
    environment = specification.get("environment_lock")
    if (
        specification.get("kind") != "lodge_managed_import"
        or not isinstance(manifest, dict)
        or not isinstance(environment, dict)
    ):
        return False

    def digest(value: dict) -> str:
        return hashlib.sha256(
            json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    return (
        digest(manifest) == version.manifest_sha256
        and digest(environment) == version.environment_lock_sha256
        and any(
            isinstance(item, dict)
            and item.get("path") == Path(version.artifact_key).name
            and item.get("sha256") == version.artifact_sha256
            and item.get("size_bytes") == version.artifact_size_bytes
            for item in manifest.get("files", [])
        )
    )


def _unrestricted_project(session: Session, project_id: uuid.UUID) -> bool:
    return bool(
        session.scalar(
            text(
                "SELECT NOT EXISTS(SELECT 1 FROM access_tuples WHERE project_id=:p) "
                "AND NOT EXISTS(SELECT 1 FROM lodge_private.legacy_access_sources "
                "WHERE project_id=:p) AND NOT EXISTS(SELECT 1 FROM "
                "lodge_private.legacy_marking_keys WHERE project_id=:p)"
            ),
            {"p": project_id},
        )
    )


def _verify_saved_input(run: ModelRun) -> None:
    with project_storage_scope(run.tenant_id, run.project_id):
        value = get_object_storage().get(run.input_manifest_key)
    if hashlib.sha256(value).hexdigest() != run.input_manifest_sha256:
        raise ValueError("The retained model input manifest does not match its recorded hash")


def recover_history(
    owner: Engine,
    runtime: Engine,
    *,
    report: Callable[[str], None],
    dry_run: bool = False,
) -> dict[str, int]:
    """Recover only the immutable subjects recorded by this migration's baseline.

    Every source is re-admitted through the runtime person's RLS connection.
    Missing, denied, changed or ambiguous originals remain preserved and are
    recorded individually; they are never certified using an empty requirement.
    """
    counts = {"recovered": 0, "unavailable": 0}
    with owner.connect() as connection:
        subjects = connection.execute(
            text(
                "SELECT 'run',r.id FROM model_runs r WHERE r.status IN "
                "('succeeded','failed','cancelled') AND NOT EXISTS(SELECT 1 FROM "
                "lodge_private.model_snapshot_receipts s WHERE s.subject_kind='run' "
                "AND s.subject_id=r.id) UNION ALL SELECT 'version',v.id FROM "
                "model_versions v WHERE NOT EXISTS(SELECT 1 FROM "
                "lodge_private.model_snapshot_receipts s WHERE "
                "s.subject_kind='version' AND s.subject_id=v.id)"
                if dry_run
                else "SELECT subject_kind,subject_id FROM "
                "lodge_private.model_history_recovery WHERE outcome IN "
                "('pending','unavailable') ORDER BY "
                "original_created_at,subject_kind,subject_id"
            )
        ).all()
    planned: dict[tuple[str, uuid.UUID], dict] = {}
    pending = [(kind, identity) for kind, identity in subjects]
    while pending:
        deferred = []
        progressed = False
        for kind, identity in pending:
            try:
                with Session(owner) as writer:
                    row: ModelRun | ModelVersion | None
                    if kind == "run":
                        row = writer.get(ModelRun, identity, with_for_update=not dry_run)
                    else:
                        row = writer.get(ModelVersion, identity, with_for_update=not dry_run)
                    if row is None:
                        raise ValueError("The retained model subject is unavailable")
                    digest = writer.scalar(
                        text(f"SELECT lodge_private.model_{kind}_digest(:id)"), {"id": identity}
                    )
                    baseline = (
                        SimpleNamespace(original_digest=digest, outcome="pending")
                        if dry_run
                        else writer.execute(
                            text(
                                "SELECT original_digest,outcome FROM "
                                "lodge_private.model_history_recovery WHERE subject_kind=:kind AND "
                                "subject_id=:id FOR UPDATE"
                            ),
                            {"kind": kind, "id": identity},
                        ).one()
                    )
                    if baseline.outcome == "recovered":
                        continue
                    if digest != baseline.original_digest:
                        raise ValueError("The model subject changed after its migration baseline")
                    sources, parent = _sources_and_parent(writer, row, kind)
                    inherited = None
                    if parent:
                        inherited = (planned.get(parent) if dry_run else None) or writer.execute(
                            text(
                                "SELECT * FROM lodge_private.model_snapshot_receipts WHERE "
                                "subject_kind=:kind AND subject_id=:id AND captured_at IS NOT NULL"
                            ),
                            {"kind": parent[0], "id": parent[1]},
                        ).mappings().one_or_none()
                        if inherited is None:
                            deferred.append((kind, identity))
                            continue
                        parent_digest = writer.scalar(
                            text(f"SELECT lodge_private.model_{parent[0]}_digest(:id)"),
                            {"id": parent[1]},
                        )
                        if inherited["digest"] != parent_digest:
                            raise ValueError("The original model dependency changed after capture")
                        if (
                            inherited["project_id"] != row.project_id
                            or inherited["tenant_id"] != row.tenant_id
                            or inherited["branch_id"] != row.project_branch_id
                        ):
                            raise ValueError("The original model source belongs to another project")
                        sources += inherited["sources"]
                    actor = row.requested_by if isinstance(row, ModelRun) else row.created_by
                    with (
                        principal_scope(AccessPrincipal("user", str(actor))),
                        tenant_scope(row.tenant_id),
                        selected_branch_scope(row.project_branch_id),
                        Session(runtime) as reader,
                    ):
                        person = reader.get(User, actor)
                        model = reader.get(ModelAsset, row.model_id)
                        if person is None or not person.is_active or model is None:
                            raise ValueError("The original person or model is no longer available")
                        proof = reader.scalar(
                            text(
                                "SELECT lodge_pipeline_snapshot_source_evidence("
                                ":p,CAST(:sources AS jsonb))"
                            ),
                            {"p": row.project_id, "sources": json.dumps(sources)},
                        )
                        reads: set[str] = set(proof["read_tuples"])
                        exports: set[str] = set(proof["export_tuples"])
                        reviewed: set[str] = set()
                        input_runs: set[str] = set()
                        if inherited:
                            reads.update(map(str, inherited["read_tuples"] or ()))
                            exports.update(map(str, inherited["export_tuples"] or ()))
                            reviewed.update(map(str, inherited.get("reviewed_runs") or ()))
                            input_runs.update(map(str, inherited["input_runs"] or ()))
                        if isinstance(row, ModelRun):
                            _verify_saved_input(row)
                            user = AuthUser(
                                user_id=str(person.id),
                                email=person.email,
                                display_name=person.display_name,
                                is_admin=person.is_admin,
                                tenant_id=person.tenant_id,
                            )
                            r, e, markings = _table_evidence(
                                reader,
                                row,
                                user,
                                lambda: None,
                                migration_review=True,
                                unrestricted_history=(
                                    _unrestricted_project(writer, row.project_id)
                                    or original_project_scope(
                                        writer, row.project_id, row.created_at
                                    )["project_scope_verified"]
                                )
                                if dry_run
                                else None,
                            )
                            reads.update(r)
                            exports.update(e)
                            reviewed.add(str(identity))
                            input_runs.add(str(identity))
                    if kind == "run" and markings and not dry_run:
                        floor = writer.scalar(
                            text("SELECT lodge_intern_access_tuple(:p,'[]',CAST(:keys AS uuid[]))"),
                            {"p": row.project_id, "keys": sorted(markings)},
                        )
                        reads.add(str(floor))
                        exports.add(str(floor))
                    planned[(kind, identity)] = {
                        "digest": digest,
                        "project_id": row.project_id,
                        "tenant_id": row.tenant_id,
                        "branch_id": row.project_branch_id,
                        "sources": sources,
                        "read_tuples": sorted(reads),
                        "export_tuples": sorted(exports),
                        "reviewed_runs": sorted(reviewed),
                        "input_runs": sorted(input_runs),
                    }
                    if dry_run:
                        counts["recovered"] += 1
                        progressed = True
                        report(f"Can recover {kind} {identity}")
                        continue
                    writer.execute(
                        text(
                            "INSERT INTO lodge_private.model_snapshot_receipts(subject_kind,"
                            "subject_id,project_id,tenant_id,branch_id,actor_id,digest,sources,"
                            "input_runs,read_tuples,export_tuples,captured_at,reviewed_runs) "
                            "VALUES(:kind,:id,:p,:tenant,:branch,:actor,:digest,CAST(:sources AS "
                            "jsonb),CAST(:runs AS uuid[]),CAST(:reads AS uuid[]),CAST(:exports AS "
                            "uuid[]),clock_timestamp(),CAST(:reviewed AS uuid[])) ON CONFLICT DO "
                            "NOTHING"
                        ),
                        {
                            "kind": kind,
                            "id": identity,
                            "p": row.project_id,
                            "tenant": row.tenant_id,
                            "branch": row.project_branch_id,
                            "actor": actor,
                            "digest": digest,
                            "sources": json.dumps(sources),
                            "runs": sorted(input_runs),
                            "reads": sorted(reads),
                            "exports": sorted(exports),
                            "reviewed": sorted(reviewed),
                        },
                    )
                    writer.execute(
                        text(
                            "UPDATE lodge_private.model_history_recovery SET "
                            "outcome='recovered',reviewed_at=clock_timestamp() WHERE "
                            "subject_kind=:kind AND subject_id=:id"
                        ),
                        {"kind": kind, "id": identity},
                    )
                    writer.commit()
                counts["recovered"] += 1
                progressed = True
            except Exception as exc:
                if dry_run:
                    counts["unavailable"] += 1
                    report(f"Cannot recover {kind} {identity}: {type(exc).__name__}: {exc}")
                    continue
                # Retain the complete per-subject failure for operator recovery.
                with owner.begin() as connection:
                    connection.execute(
                        text(
                            "UPDATE lodge_private.model_history_recovery SET "
                            "outcome='unavailable',failure=:failure,reviewed_at=clock_timestamp() "
                            "WHERE subject_kind=:kind AND subject_id=:id"
                        ),
                        {"kind": kind, "id": identity, "failure": f"{type(exc).__name__}: {exc}"},
                    )
                counts["unavailable"] += 1
            report(
                f"Model history review: {counts['recovered']} recovered; "
                f"{counts['unavailable']} unavailable"
            )
        if not progressed and deferred:
            if not dry_run:
                with owner.begin() as connection:
                    for kind, identity in deferred:
                        connection.execute(
                            text(
                                "UPDATE lodge_private.model_history_recovery SET "
                                "outcome='unavailable',failure="
                                "'An original model dependency could not be recovered',"
                                "reviewed_at=clock_timestamp() WHERE subject_kind=:kind "
                                "AND subject_id=:id"
                            ),
                            {"kind": kind, "id": identity},
                        )
            else:
                for kind, identity in deferred:
                    report(f"Cannot recover {kind} {identity}: original dependency unavailable")
            counts["unavailable"] += len(deferred)
            break
        pending = deferred
    return counts
