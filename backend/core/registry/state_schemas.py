"""Pydantic schemas for ``WorkspaceSnapshot.state`` JSONB blobs.

Each workspace type stores a different shape in the snapshot's ``state``
column. The schemas are intentionally permissive today (``extra="allow"``)
so they don't reject any existing production payloads — they exist so
every :class:`WorkspaceModule` declares one and so per-field validation
can be tightened workspace-by-workspace later.

When tightening: switch ``extra`` to ``"forbid"`` per workspace, run
the validation utility against a prod snapshot of the dev DB, fix
mismatches in the schema or the writer, then flip the API to reject.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict


class _PermissiveBase(BaseModel):
    """Base for placeholder schemas — accepts unknown fields.

    Subclassed per workspace so future tightening can target one shape
    at a time; today every workspace's state passes regardless of shape.
    """

    model_config = ConfigDict(extra="allow")

    workspace_id: Optional[str] = None


class NetworkWorkspaceState(_PermissiveBase):
    """Network workspace UI state: panes, focus, filters, encoders."""


class DocumentWorkspaceState(_PermissiveBase):
    """Document workspace state: active tab, current scroll/selection."""


class TransformState(_PermissiveBase):
    """Transform workspace state: active tab, version, output pointer."""


class WorkflowAutomationState(_PermissiveBase):
    """Automation builder state: selected node, graph view, run focus."""


class SpreadsheetWorkspaceState(_PermissiveBase):
    """Univer spreadsheet workspace state: active sheet, selection,
    workbook hydration pointer. Permissive today; tightening will
    enforce the Univer ``IWorkbookData`` shape when the realtime
    path stabilises."""


class VideoWorkspaceState(_PermissiveBase):
    """Video playback position, active annotation, and transcript selection."""


class OntologyWorkspaceState(_PermissiveBase):
    """Ontology Studio state: mode (operate/build), active section,
    selected type/action/object, graph layout, filters. The operate-side
    keys came from the retired Operations workspace state."""


class AppWorkspaceState(_PermissiveBase):
    """React app workspace UI state: active file, preview, pane sizes."""


class ModelStudioState(_PermissiveBase):
    """Project model portfolio state: selected model, creation mode, section."""


class PublicationState(_PermissiveBase):
    """Publication-as-workspace state: read-only viewer position/tabs."""
