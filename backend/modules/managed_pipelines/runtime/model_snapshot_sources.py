"""Revalidate model inputs cited by saved pipeline snapshots."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import get_access_principal
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError

Operation = Literal["read", "export"]


def _require_model_sources(session: Session, project: uuid.UUID, sources, operation: Operation):
    from fastapi import HTTPException

    from backend.models.modeling.lifecycle import ModelRun, ModelVersion
    from backend.models.modeling.serving import ModelInferenceRequest
    from backend.modules.modeling.errors import ModelAdmissionError
    from backend.modules.modeling.serving_intents import require_serving_intent
    from backend.modules.modeling.snapshot_access import require_run, require_version

    checked = set()
    for source in sources:
        subject = source.get("model_subject")
        if subject is None:
            continue
        try:
            kind, identity = subject["kind"], uuid.UUID(subject["id"])
            if source["asset_kind"] != "model" or kind not in {"run", "version", "inference"}:
                raise ValueError
            if (kind, identity) in checked:
                continue
            model_type = {
                "run": ModelRun,
                "version": ModelVersion,
                "inference": ModelInferenceRequest,
            }[kind]
            row: Any = session.get(model_type, identity)
            if row is None or row.project_id != project or str(row.model_id) != source["asset_id"]:
                raise ValueError
            if kind == "run":
                require_run(session, row, operation=operation)
            elif kind == "version":
                require_version(session, row, operation=operation)
            else:
                evidence = require_serving_intent(session, row)
                if operation == "export":
                    version = session.get(ModelVersion, row.model_version_id)
                    if version is None:
                        raise ValueError
                    require_version(session, version, operation="export")
                    principal = get_access_principal()
                    if principal is None or principal.kind != "user":
                        raise ValueError
                    required = {
                        uuid.UUID(str(value)) for value in evidence.get("export_tuples", ())
                    }
                    if required:
                        visible = set(
                            session.execute(
                                text(
                                    "SELECT tuple_id FROM principal_visible_tuples "
                                    "WHERE project_id=:project AND principal_kind=:kind "
                                    "AND principal_id=:principal AND tuple_id = ANY(:required)"
                                ),
                                {
                                    "project": project,
                                    "kind": principal.kind,
                                    "principal": principal.principal_id,
                                    "required": list(required),
                                },
                            ).scalars()
                        )
                        if required - visible:
                            raise ValueError
            checked.add((kind, identity))
        except (
            KeyError,
            ValueError,
            TypeError,
            ModelAdmissionError,
            PermissionError,
            HTTPException,
        ):
            raise ManagedPipelineValidationError(
                "The pipeline includes model content unavailable to this person"
            ) from None
