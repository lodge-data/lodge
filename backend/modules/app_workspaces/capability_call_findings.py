"""Findings for app code that calls a capability apps cannot reach.

``call(name, ...)`` from ``@lodge/sdk`` reaches only the agent capabilities
explicitly exposed to apps. An agent that knows its own tools tends to call one
of them from app code (``query_project_sql`` is the usual one); the app then
compiles, renders, and fails every data request with "App capability not
found". The write result is where the agent hears about it, before a preview
run. Advisory, like every other source finding.
"""

from __future__ import annotations

import re
from typing import Mapping

from backend.modules.app_workspaces.capability_names import APP_WORKSPACE_CAPABILITY_NAMES
from backend.modules.app_workspaces.static_analysis_types import SCRIPT_EXTENSIONS, Finding

_LITERAL_CALL = re.compile(r"""\bcall\(\s*(['"`])([A-Za-z_][A-Za-z0-9_]*)\1""")
_CALLABLE = ", ".join(sorted(APP_WORKSPACE_CAPABILITY_NAMES))


def capability_call_findings(source_files: Mapping[str, str]) -> list[Finding]:
    """Name each file that calls, by literal name, a capability apps cannot call."""

    findings: list[Finding] = []
    for path in sorted(source_files):
        if not path.endswith(SCRIPT_EXTENSIONS):
            continue
        names = {
            match[2]
            for match in _LITERAL_CALL.finditer(source_files[path])
            if match[2] not in APP_WORKSPACE_CAPABILITY_NAMES
        }
        for name in sorted(names):
            findings.append(
                Finding(
                    kind="unavailable_app_capability",
                    path=path,
                    message=(
                        f"call({name!r}) fails in apps with 'App capability not found': "
                        f"only {_CALLABLE} are callable. Read records with listEntities "
                        "or getEntities, and values Lodge computed with "
                        "getEntityComputedValues."
                    ),
                )
            )
    return findings


__all__ = ["capability_call_findings"]
