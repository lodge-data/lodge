"""Transform template library API.

Exposes the curated starter recipes from
:mod:`backend.core.transforms.templates` over HTTP:

- ``GET /api/transform-templates`` — browseable list (summary
  shape, no source_code) optionally filtered by ``category`` or
  ``kind``.
- ``GET /api/transform-templates/{template_id}`` — full template
  including source_code.
- ``POST /api/projects/{project_id}/transforms/from-template/{template_id}``
  — instantiate a template into a project as a new Transform.
  Auto-generates a unique display_name within the project so a
  one-click clone never 409s on a name collision; operators can
  rename the clone with the normal PATCH endpoint.

Auth:
- List + read: any authenticated user (templates are platform-
  curated content with no per-tenant scoping).
- Instantiate: requires the ``transform.write`` capability on the
  project, the same boundary as POST /api/transforms. It has never
  been plain project access; the route required an editor before this
  capability named the authority.
"""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.transforms.templates import (
    TransformTemplate,
    get_template,
    list_templates,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform, TransformRead
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle_events import publish_asset_created
from backend.modules.transforms.input_contract import (
    TransformInputContractError,
    validate_transform_inputs,
)
from backend.modules.versions import (
    TransformSnapshotError,
    snapshot_transform,
)

logger = logging.getLogger(__name__)

# Sentinel used in template ``default_inputs`` to mark slots
# the operator must fill in before the transform can run. Kept
# here (and matching ``templates._PLACEHOLDER_ID``) so the
# instantiation endpoint can detect un-replaced slots and stamp
# a ``_placeholder`` flag on the cloned inputs.
_PLACEHOLDER_INPUT_ID = "<replace-with-datatable-id>"

router = APIRouter(tags=["transforms", "templates"])


class TransformTemplateSummary(BaseModel):
    """List-shape (no source_code) so a long catalog doesn't
    blow the response. Clients fetch a specific template's full
    payload via the detail endpoint."""

    id: str
    title: str
    description: str
    category: str
    kind: str
    deprecated: bool
    default_input_count: int


class TransformTemplateRead(BaseModel):
    """Full template including source_code + default_inputs
    schema. The instantiation endpoint copies these byte-for-
    byte into a new Transform."""

    id: str
    title: str
    description: str
    category: str
    kind: str
    source_code: str
    default_inputs: list[dict[str, str]]
    deprecated: bool


def _to_summary(t: TransformTemplate) -> TransformTemplateSummary:
    return TransformTemplateSummary(
        id=t.id,
        title=t.title,
        description=t.description,
        category=t.category,
        kind=t.kind,
        deprecated=t.deprecated,
        default_input_count=len(t.default_inputs),
    )


def _to_read(t: TransformTemplate) -> TransformTemplateRead:
    return TransformTemplateRead(
        id=t.id,
        title=t.title,
        description=t.description,
        category=t.category,
        kind=t.kind,
        source_code=t.source_code,
        default_inputs=[dict(entry) for entry in t.default_inputs],
        deprecated=t.deprecated,
    )


@router.get(
    "/transform-templates",
    response_model=list[TransformTemplateSummary],
)
def list_transform_templates(
    category: Optional[str] = Query(default=None),
    kind: Optional[str] = Query(default=None),
    include_deprecated: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> list[TransformTemplateSummary]:
    """Browse the curated template catalog. Filters compose;
    omitting both returns the full active set."""
    rows = list_templates(include_deprecated=include_deprecated)
    if category is not None:
        rows = tuple(t for t in rows if t.category == category)
    if kind is not None:
        rows = tuple(t for t in rows if t.kind == kind)
    return [_to_summary(t) for t in rows]


@router.get(
    "/transform-templates/{template_id}",
    response_model=TransformTemplateRead,
)
def read_transform_template(
    template_id: str,
    user: AuthUser = Depends(get_current_user),
) -> TransformTemplateRead:
    template = get_template(template_id)
    if template is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Template {template_id!r} not found",
        )
    return _to_read(template)


@router.post(
    "/projects/{project_id}/transforms/from-template/{template_id}",
    response_model=TransformRead,
    status_code=status.HTTP_201_CREATED,
)
def instantiate_from_template(
    project_id: uuid.UUID,
    template_id: str,
    user: AuthUser = Depends(get_current_user),
    input_bindings: Optional[dict[str, uuid.UUID]] = Body(default=None),
) -> TransformRead:
    """Clone a template into a project as a new Transform.

        ``input_bindings`` maps each input slot name (e.g. ``"src"``,
        ``"left"``, ``"right"``) to the id of a DataTable in this
        project. For SQL templates with ``sql_placeholder`` on their
        input slots, the corresponding placeholder string in the
        source_code is replaced with the DataTable's ``pg_table_name``
        so the transform can be run immediately. Slots omitted from
        ``input_bindings`` keep their placeholder strings and will
        fail at execution time with an actionable error.

    Auto-generates a unique display_name within the project
    (template title + numeric suffix on collision) so a one-
    click clone never bounces off the unique constraint. The
    operator can rename the clone with the normal PATCH endpoint.
    """
    template = get_template(template_id)
    if template is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Template {template_id!r} not found",
        )

    with get_session() as session:
        verify_project_capability(session, project_id, user, required_capability="transform.write")
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
        actor_id = parse_actor(user)

        # Find a unique display_name within the project. ONE
        # query fetches every existing name that starts with
        # the base, then we pick the first free slot in Python.
        # The naive per-attempt SELECT loop was a project-
        # scoped DoS surface — a malicious member could
        # pre-create N transforms named "Foo (1)..(N)" and burn
        # N round-trips on every legitimate clone afterwards.
        base_name = template.title
        existing_names: set[str] = {
            row[0]
            for row in session.execute(
                select(Transform.display_name).where(
                    Transform.project_id == project_id,
                    Transform.display_name.like(f"{base_name}%"),  # type: ignore[attr-defined]
                )
            )
        }
        candidate: Optional[str] = None
        # Try the bare title first; then "Foo (2)", "Foo (3)",
        # ... up to (101) which gives 100 total candidates. Cap
        # exists so a pathologically named project surfaces a
        # clean 409 rather than spinning indefinitely.
        for attempt_name in [base_name] + [f"{base_name} ({i})" for i in range(2, 102)]:
            if attempt_name not in existing_names:
                candidate = attempt_name
                break
        if candidate is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Could not find a unique display_name in this project "
                    f"after 100 attempts (base: {base_name!r}). Rename "
                    "existing copies and retry."
                ),
            )

        # Resolve input_bindings: for each bound slot, fetch
        # the DataTable (must belong to this project) and
        # substitute its pg_table_name into the source_code
        # wherever the slot's sql_placeholder appears.
        resolved_pg_names: dict[str, str] = {}  # slot_name → pg_table_name
        if input_bindings:
            for slot_name, datatable_id in input_bindings.items():
                dt = visible_scoped_row_or_none(session, DataTable, datatable_id)
                if dt is None or dt.project_id != project_id:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=(f"DataTable {datatable_id!r} not found in project {project_id!r}"),
                    )
                resolved_pg_names[slot_name] = dt.pg_table_name

        # Build the final source_code: replace each sql_placeholder
        # with the resolved pg_table_name for that slot. Placeholders
        # appear inside double-quotes in the template source, e.g.
        # FROM "<replace-with-input-pg-table-name>". After
        # substitution: FROM "data_289f10e6_mytable".
        source_code = template.source_code
        for entry in template.default_inputs:
            slot_name = entry.get("name", "")
            placeholder = entry.get("sql_placeholder")
            if placeholder and slot_name in resolved_pg_names:
                source_code = source_code.replace(placeholder, resolved_pg_names[slot_name])

        # Build cloned inputs list. Bound slots get the real
        # DataTable id; unbound slots keep the placeholder marker
        # so the editor can surface a warning.
        cloned_inputs: list[dict] = []
        unbound_slots: list[str] = []
        for entry in template.default_inputs:
            cloned: dict = dict(entry)
            slot_name = cloned.get("name", "")
            if slot_name in resolved_pg_names and input_bindings:
                cloned["id"] = str(input_bindings[slot_name])
            elif cloned.get("id") == _PLACEHOLDER_INPUT_ID:
                cloned["_placeholder"] = True
                unbound_slots.append(slot_name or "<unnamed>")
            cloned_inputs.append(cloned)
        if unbound_slots:
            logger.info(
                "Transform from template %s has %d unbound input slot(s): %s "
                "— operator must replace placeholder ids before /run",
                template.id,
                len(unbound_slots),
                ", ".join(unbound_slots),
            )

        try:
            validate_transform_inputs(
                session,
                project_id=project_id,
                inputs=cloned_inputs,
                allow_placeholders=True,
            )
        except TransformInputContractError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        t = Transform(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project_id,
            display_name=candidate,
            description=template.description,
            kind=template.kind,
            source_code=source_code,
            inputs=cloned_inputs,
            created_by=actor_id,
        )
        session.add(t)
        try:
            session.flush()
        except IntegrityError as exc:
            # Concurrent clone race: another writer landed the
            # name we picked between our SELECT and our INSERT.
            # The unique constraint catches this; surface as
            # 409 with the same retry guidance instead of a
            # generic 500.
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Concurrent clone landed the same display_name. "
                    "Retry — the auto-suffix will pick the next slot."
                ),
            ) from exc

        # Mirror POST /api/transforms — capture v1 snapshot at
        # birth so the version-history UI has a from-creation
        # checkpoint and subsequent edits land as v2, v3, ...
        try:
            snapshot_transform(
                session,
                t.id,
                label=f"from_template:{template.id}",
                actor_id=actor_id,
            )
        except TransformSnapshotError as exc:
            logger.exception("failed to capture v1 snapshot for transform %s", t.id)
            raise HTTPException(status_code=500, detail="snapshot failed") from exc

        publish_asset_created(
            session,
            asset_kind=AssetKind.TRANSFORM,
            asset_id=t.id,
            project_id=t.project_id,
            tenant_id=t.tenant_id,
            actor_id=actor_id,
            payload={
                "name": t.display_name,
                "kind": t.kind,
                "template_id": template.id,
            },
        )
        session.commit()
        session.refresh(t)
        logger.info(
            "Transform from template: id=%s template=%s project=%s actor=%s",
            t.id,
            template.id,
            project_id,
            actor_id,
        )
        return TransformRead.model_validate(t)
