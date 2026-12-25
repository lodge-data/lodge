"""MCP tool annotations, from each operation's reviewed effect in the public manifest.

Chat clients ask a person before running a tool that is not read-only, and warn
harder before a destructive one, so these hints must be true. The HTTP method
alone cannot say: a POST can be a read (a batch lookup), an additive write (a
new record) or a destructive one (a merge into Main, a cancellation, an
overwrite). GET operations are reads and DELETE operations are destructive by
definition. Every POST, PUT and PATCH declares ``mcp_effect`` in
``backend/api/public_api_manifest.json``:

* ``read``: changes nothing in Lodge;
* ``additive``: only adds (a record, a version, a draft, a job that writes
  nothing existing), never changes or removes what exists;
* ``destructive``: changes, replaces, removes, merges, cancels, changes who can
  see something, or runs work that rewrites existing data. Being reversible in
  Lodge does not make an operation additive.

``mcp_open_world: true`` marks an operation that reaches past Lodge: an
external system through a connector, or the public internet through a
published app.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from backend.api.public_contract import public_operations

EFFECTS = ("read", "additive", "destructive")
_IMPLIED_EFFECT = {"GET": "read", "DELETE": "destructive"}
_IDEMPOTENT_METHODS = ("GET", "PUT", "DELETE")

# The hand-written tools (instructions, links, live progress) only read Lodge.
READ_ONLY_ANNOTATIONS: dict[str, bool] = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}


def as_listed(definition: dict[str, Any], scopes: tuple[str, ...] = ()) -> dict[str, Any]:
    """``definition`` as ``tools/list`` sends it: titled annotations and its ``securitySchemes``.

    Directories show ``annotations.title`` as the tool's name (Claude's connector review
    flags a tool without one), so it repeats the tool's ``title``. Every Lodge tool needs a
    signed-in account: ``securitySchemes`` is set at the top level and mirrored in ``_meta``
    for clients that read only ``_meta``.
    """

    schemes = [{"type": "oauth2", "scopes": list(scopes)}]
    meta = {**definition.get("_meta", {}), "securitySchemes": schemes}
    annotations = {"title": definition["title"], **definition["annotations"]}
    return {**definition, "annotations": annotations, "securitySchemes": schemes, "_meta": meta}


@lru_cache(maxsize=1)
def _declarations() -> dict[tuple[str, str], dict[str, Any]]:
    return {(op["method"].upper(), op["path"]): op for op in public_operations()}


def _declaration(method: str, path: str) -> dict[str, Any]:
    declaration = _declarations().get((method, path))
    if declaration is None:
        raise RuntimeError(f"{method} {path} is not in the public API manifest")
    return declaration


def effect_of(method: str, path: str, declaration: dict[str, Any] | None = None) -> str:
    """The reviewed effect of one public operation; raises when it is missing or wrong."""

    upper = method.upper()
    declaration = declaration or _declaration(upper, path)
    declared = declaration.get("mcp_effect")
    implied = _IMPLIED_EFFECT.get(upper)
    if implied is not None:
        if declared is not None and declared != implied:
            raise RuntimeError(f"{upper} {path} is always {implied}; remove mcp_effect")
        return implied
    if declared not in EFFECTS:
        raise RuntimeError(
            f"{upper} {path} must declare mcp_effect as one of {', '.join(EFFECTS)} "
            "in backend/api/public_api_manifest.json"
        )
    return declared


def annotations_for(method: str, path: str) -> dict[str, bool]:
    upper = method.upper()
    declaration = _declaration(upper, path)
    effect = effect_of(upper, path, declaration)
    return {
        "readOnlyHint": effect == "read",
        "destructiveHint": effect == "destructive",
        "idempotentHint": effect == "read" or upper in _IDEMPOTENT_METHODS,
        "openWorldHint": bool(declaration.get("mcp_open_world")),
    }


__all__ = ["EFFECTS", "READ_ONLY_ANNOTATIONS", "annotations_for", "as_listed", "effect_of"]
