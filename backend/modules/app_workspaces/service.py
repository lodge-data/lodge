"""Creation and versioned mutation of React app workspaces."""

from __future__ import annotations

import json
import uuid
from collections.abc import Collection
from typing import Any

from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import Session

from backend.models.assets.edges import EmitterEnvelope
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.app_contracts import (
    validate_dependencies,
    validate_description,
    validate_name,
    validate_source_directories,
    validate_source_files,
)
from backend.modules.app_workspaces.compiler import check_changed_script_syntax
from backend.modules.app_workspaces.embedded_data_guard import check_changed_embedded_data
from backend.modules.app_workspaces.file_rows_guard import check_file_rows
from backend.modules.app_workspaces.ide_filesystem import dependencies_from_package_json
from backend.modules.app_workspaces.locking import lock_visible_app_workspace
from backend.modules.app_workspaces.older_copy_guard import refuse_older_copies
from backend.modules.assets import AssetKind
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.provenance.mutation_gateway import record_asset_state_write
from backend.modules.versions.core.service import create_version

DEFAULT_DEPENDENCIES = {
    "react": "19.2.5",
    "react-dom": "19.2.5",
}

DEFAULT_SOURCE_FILES = {
    "package.json": json.dumps(
        {
            "dependencies": DEFAULT_DEPENDENCIES,
            "private": True,
            "type": "module",
        },
        indent=2,
        sort_keys=True,
    )
    + "\n",
    "src/main.tsx": """import React from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import './styles.css';

createRoot(document.getElementById('root')!).render(
  <React.StrictMode><App /></React.StrictMode>,
);
""",
    "src/App.tsx": """import { useEffect, useState } from 'react';
import { listEntities, listEntityTypes } from '@lodge/sdk';

type Entity = { id: string; canonical_name?: string; entity_type?: string };

export default function App() {
  const [entities, setEntities] = useState<Entity[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [types, setTypes] = useState<unknown[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    Promise.all([listEntities({ view: 'summary' }), listEntityTypes()])
      .then(([entityPage, entityTypes]) => {
        setEntities(entityPage.items as Entity[]);
        setHasMore(entityPage.hasMore);
        setTypes(entityTypes);
      })
      .catch((reason: unknown) => {
        setError(reason instanceof Error ? reason.message : String(reason));
      })
      .finally(() => setLoading(false));
  }, []);

  const shell = 'min-h-screen bg-background p-3 text-sm text-foreground';
  if (loading) return <main className={shell}>Loading project data…</main>;
  if (error) return <main className={shell} role="alert">{error}</main>;
  if (entities.length === 0) {
    return <main className={shell}>No entities found in this project.</main>;
  }

  return (
    <main className={shell}>
      <header
        className="flex min-h-9 items-center justify-between gap-3 border-b border-border px-1"
      >
        <h1 className="font-medium">Project entities</h1>
        <span className="text-xs text-muted-foreground">
          {entities.length}{hasMore ? '+' : ''} shown · {types.length} types
        </span>
      </header>
      <ul className="divide-y divide-border">
        {entities.map((entity) => (
          <li className="flex min-h-9 items-center justify-between gap-3 px-1" key={entity.id}>
            <strong className="min-w-0 truncate font-medium">
              {entity.canonical_name ?? entity.id}
            </strong>
            <span className="shrink-0 text-xs text-muted-foreground">
              {entity.entity_type ?? 'Entity'}
            </span>
          </li>
        ))}
      </ul>
    </main>
  );
}
""",
    "src/styles.css": """/* Lodge's neutral workbench theme is inherited by default.
   Add app-specific rules here only when the requested design needs them. */
""",
}

DEFAULT_SOURCE_DIRECTORIES = ["src"]


class AppWorkspaceRevisionConflict(ValueError):
    """An edit targeted a stale workspace revision."""


def create_app_workspace(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    name: str,
    description: str | None = None,
    source_files: dict[str, str] | None = None,
    source_directories: list[str] | None = None,
    dependencies: dict[str, str] | None = None,
    workspace_id: uuid.UUID | None = None,
) -> AppWorkspace:
    """Create an app. ``workspace_id`` lets a caller that writes references to
    the new app before creating it choose its id.

    Without explicit ``dependencies``, a ``package.json`` in ``source_files``
    declares them, as it does on every update: the build pins exactly what the
    app's package.json names.
    """
    if source_files is not None and dependencies is None and "package.json" in source_files:
        source_files = dict(source_files)
        dependencies = dependencies_from_package_json(source_files)
    validated_source = validate_source_files(
        DEFAULT_SOURCE_FILES if source_files is None else source_files
    )
    check_changed_embedded_data(None, validated_source)
    check_file_rows(None, validated_source)
    workspace = AppWorkspace(
        id=workspace_id or uuid.uuid4(),
        project_id=project_id,
        tenant_id=tenant_id,
        name=validate_name(name),
        description=validate_description(description),
        source_files=validated_source,
        source_directories=validate_source_directories(
            DEFAULT_SOURCE_DIRECTORIES if source_directories is None else source_directories,
            validated_source,
        ),
        dependencies=validate_dependencies(
            DEFAULT_DEPENDENCIES if dependencies is None else dependencies
        ),
        created_by=actor_id,
        revision=1,
    )
    session.add(workspace)
    session.flush()
    return workspace


def update_app_workspace(
    session: Session,
    *,
    workspace: AppWorkspace,
    actor_id: uuid.UUID | None,
    expected_revision: int | None,
    name: str | None = None,
    description: str | None = None,
    source_files: dict[str, str] | None = None,
    source_directories: list[str] | None = None,
    dependencies: dict[str, str] | None = None,
    emitter: EmitterEnvelope | None = None,
    tool_name: str = "app_workspace.patch",
    change_report: dict[str, list[str]] | None = None,
    check_script_syntax: bool = False,
    sent_whole: Collection[str] = (),
) -> AppWorkspace:
    """Apply one revision-guarded edit. ``change_report``, when given, receives the
    ``changed`` and ``deleted`` source paths this call produced. ``sent_whole`` names
    files the caller sent complete, which may not be older copies of themselves."""

    material_requested = (
        source_files is not None or source_directories is not None or dependencies is not None
    )
    if material_requested and expected_revision is None:
        raise ValueError("expected_revision is required when changing app source or dependencies")

    validated_source = validate_source_files(source_files) if source_files is not None else None
    validated_directories = validate_source_directories(
        source_directories if source_directories is not None else workspace.source_directories,
        validated_source if validated_source is not None else workspace.source_files,
    )
    validated_dependencies = (
        validate_dependencies(dependencies) if dependencies is not None else None
    )
    validated_name = validate_name(name) if name is not None else None
    validated_description = validate_description(description) if description is not None else None
    if check_script_syntax and validated_source is not None:
        check_changed_script_syntax(workspace.source_files, validated_source)
    if validated_source is not None:
        check_changed_embedded_data(workspace.source_files, validated_source)
        check_file_rows(workspace.source_files, validated_source)

    # Serialize against the physical row supplied by the caller. On a branch,
    # this also serializes creation of the first copy-on-write row from Main.
    locked = lock_visible_app_workspace(session, workspace.id)
    if locked is None:
        raise ValueError("App workspace not found")
    workspace = locked
    if expected_revision is not None and expected_revision != workspace.revision:
        raise AppWorkspaceRevisionConflict(
            f"revision conflict: expected {expected_revision}, current {workspace.revision}"
        )
    changed_paths, deleted_paths = source_diff(workspace.source_files, validated_source)
    if change_report is not None:
        change_report["changed"], change_report["deleted"] = changed_paths, deleted_paths
    if validated_source is not None and sent_whole:
        refuse_older_copies(
            session,
            workspace,
            after=validated_source,
            sent_whole=sent_whole,
            deleted=deleted_paths,
        )
    material_change = (
        (validated_source is not None and validated_source != workspace.source_files)
        or (
            source_directories is not None and validated_directories != workspace.source_directories
        )
        or (validated_dependencies is not None and validated_dependencies != workspace.dependencies)
    )
    renamed = (validated_name is not None and validated_name != workspace.name) or (
        description is not None and validated_description != workspace.description
    )
    if not material_change and not renamed:
        # Nothing to write: no version, no audit row, and on a branch no working
        # copy recording a "change" that changes nothing.
        return workspace

    forked = ensure_working_copy(
        session,
        workspace,
        resource_kind=AssetKind.APP_WORKSPACE.value,
        display_name=workspace.name,
        actor_id=actor_id,
    )
    if forked.id != workspace.id:
        locked = lock_visible_app_workspace(session, forked.id)
        if locked is None:
            raise ValueError("App workspace not found")
        workspace = locked
    if material_change:
        create_version(
            session,
            AssetKind.APP_WORKSPACE,
            workspace.id,
            app_workspace_snapshot(workspace),
            label=f"v{workspace.revision}",
            actor_id=actor_id,
            tenant_id=workspace.tenant_id,
        )
        record_asset_state_write(
            session,
            target_kind=AssetKind.APP_WORKSPACE,
            target_id=workspace.id,
            project_id=workspace.project_id,
            tenant_id=workspace.tenant_id,
            actor_id=actor_id,
            operation_type="app_source_edit",
            tool_name=tool_name,
            unit_key="asset:source",
            locator={},
            emitter=emitter,
            metadata_json={
                "prior_revision": workspace.revision,
                "changed_paths": changed_paths,
                "deleted_paths": deleted_paths,
            },
        )
        if validated_source is not None and validated_source != workspace.source_files:
            workspace.source_files = validated_source
            flag_modified(workspace, "source_files")
        if source_directories is not None and validated_directories != workspace.source_directories:
            workspace.source_directories = validated_directories
            flag_modified(workspace, "source_directories")
        if validated_dependencies is not None and validated_dependencies != workspace.dependencies:
            workspace.dependencies = validated_dependencies
            flag_modified(workspace, "dependencies")
        workspace.revision += 1
    if validated_name is not None:
        workspace.name = validated_name
    if description is not None:
        workspace.description = validated_description
    session.add(workspace)
    session.flush()
    return workspace


def source_diff(
    before: dict[str, str], after: dict[str, str] | None
) -> tuple[list[str], list[str]]:
    """Paths created or changed, and paths removed, between two source trees."""

    if after is None:
        return [], []
    changed = sorted(path for path, text in after.items() if before.get(path) != text)
    deleted = sorted(path for path in before if path not in after)
    return changed, deleted


def app_workspace_snapshot(workspace: AppWorkspace) -> dict[str, Any]:
    return {
        "name": workspace.name,
        "description": workspace.description,
        "source_files": dict(workspace.source_files),
        "source_directories": list(workspace.source_directories),
        "dependencies": dict(workspace.dependencies),
        "revision": workspace.revision,
    }


__all__ = [
    "DEFAULT_DEPENDENCIES",
    "DEFAULT_SOURCE_FILES",
    "DEFAULT_SOURCE_DIRECTORIES",
    "AppWorkspaceRevisionConflict",
    "app_workspace_snapshot",
    "create_app_workspace",
    "update_app_workspace",
]
