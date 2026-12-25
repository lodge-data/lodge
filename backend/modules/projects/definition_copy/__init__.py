"""Copy a template project's definition (never its data) into another project."""

from backend.modules.projects.definition_copy.engine import copy_project_definition
from backend.modules.projects.definition_copy.errors import DefinitionCopyError
from backend.modules.projects.definition_copy.markers import copy_markers, report_from_markers
from backend.modules.projects.definition_copy.report import CopyReport, pipeline_uses_customer_ai

__all__ = [
    "CopyReport",
    "DefinitionCopyError",
    "copy_markers",
    "copy_project_definition",
    "pipeline_uses_customer_ai",
    "report_from_markers",
]
