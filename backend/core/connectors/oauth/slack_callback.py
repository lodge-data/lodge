"""Record which Slack workspace a sign-in installed into.

Slack installs a bot into one workspace per sign-in and names it in the token
response. That workspace is part of what the login can reach, so it is stored
on the account and nobody has to find and type a ``T…`` ID.
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import HTTPException

WORKSPACE_ID_RE = re.compile(r"T[A-Z0-9]+")


def callback_workspace(token_response: dict[str, Any]) -> dict[str, str]:
    team = token_response.get("team")
    if not isinstance(team, dict):
        # Org-wide (Enterprise Grid) installs carry no single workspace.
        raise HTTPException(
            400,
            "Slack connected to an organization, not a workspace. "
            "Install the Lodge app into one workspace and try again.",
        )
    workspace_id = str(team.get("id") or "")
    if not WORKSPACE_ID_RE.fullmatch(workspace_id):
        raise HTTPException(400, "Slack returned an invalid workspace. Try again.")
    return {"workspace_id": workspace_id}
