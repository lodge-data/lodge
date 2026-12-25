from backend.core.publishing.base import (
    PublishAdapter,
    UnknownSourceTypeError,
    get_adapter,
    register_adapter,
    registered_source_types,
)
from backend.core.publishing.document_workspace import DocumentWorkspacePublishAdapter
from backend.core.publishing.network import NetworkPublishAdapter
from backend.core.publishing.service import (
    list_visible_publications,
    publish,
    unpublish,
)
from backend.core.publishing.spreadsheet import SpreadsheetPublishAdapter
from backend.core.publishing.transform import TransformPublishAdapter
from backend.core.registry import all_workspace_modules

# Register every adapter that the workspace module registry declares.
# Re-registration is idempotent: ``register_adapter`` overwrites by
# ``source_type`` key, so importing this module twice (e.g. via test
# fixtures) does not create duplicates.
for _module in all_workspace_modules():
    if _module.publish_adapter_factory is not None:
        register_adapter(_module.publish_adapter_factory())

__all__ = [
    "PublishAdapter",
    "UnknownSourceTypeError",
    "get_adapter",
    "register_adapter",
    "registered_source_types",
    "DocumentWorkspacePublishAdapter",
    "NetworkPublishAdapter",
    "SpreadsheetPublishAdapter",
    "TransformPublishAdapter",
    "list_visible_publications",
    "publish",
    "unpublish",
]
