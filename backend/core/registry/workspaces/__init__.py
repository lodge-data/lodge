"""Workspace module instances — one per active workspace type.

Each module file owns its workspace's full metadata bundle (asset
fields + workspace fields + integration callables). Files are
deliberately small: state-schema reference, project resolver,
optional publish adapter / snapshot recorder factories, then the
:class:`WorkspaceModule` instance.

The asset registry imports the instances from here and slots them
into ``_ENTRIES`` alongside the non-workspace asset modules.
"""

from backend.core.registry.workspaces.app import APP_WORKSPACE_MODULE
from backend.core.registry.workspaces.document_workspace import (
    DOCUMENT_WORKSPACE_MODULE,
)
from backend.core.registry.workspaces.model_studio import MODEL_STUDIO_MODULE
from backend.core.registry.workspaces.network import NETWORK_WORKSPACE_MODULE
from backend.core.registry.workspaces.ontology import ONTOLOGY_WORKSPACE_MODULE
from backend.core.registry.workspaces.published_dataset import (
    PUBLISHED_DATASET_MODULE,
)
from backend.core.registry.workspaces.spreadsheet import SPREADSHEET_WORKSPACE_MODULE
from backend.core.registry.workspaces.transform import TRANSFORM_MODULE
from backend.core.registry.workspaces.video import VIDEO_WORKSPACE_MODULE
from backend.core.registry.workspaces.workflow_automation import (
    WORKFLOW_AUTOMATION_MODULE,
)

__all__ = [
    "APP_WORKSPACE_MODULE",
    "DOCUMENT_WORKSPACE_MODULE",
    "NETWORK_WORKSPACE_MODULE",
    "MODEL_STUDIO_MODULE",
    "ONTOLOGY_WORKSPACE_MODULE",
    "PUBLISHED_DATASET_MODULE",
    "SPREADSHEET_WORKSPACE_MODULE",
    "TRANSFORM_MODULE",
    "VIDEO_WORKSPACE_MODULE",
    "WORKFLOW_AUTOMATION_MODULE",
]
