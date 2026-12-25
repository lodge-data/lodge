"""Which agent capabilities App Workspace code may call, with no runtime imports.

Kept apart from ``capabilities`` (which builds the executable catalog from the
agent tools) so the static analyzer and the SDK reference can name the
allowlist without importing every tool.
"""

from __future__ import annotations

APP_WORKSPACE_CAPABILITY_NAMES = frozenset(
    {"infer_model", "query_ontology", "query_spreadsheet_workspace"}
)
APP_WORKSPACE_MUTATION_CAPABILITY_NAMES = frozenset({"infer_model"})

__all__ = ["APP_WORKSPACE_CAPABILITY_NAMES", "APP_WORKSPACE_MUTATION_CAPABILITY_NAMES"]
