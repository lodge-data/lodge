"""Find the ontology fields an app edits, and review whether those edits reach their sources."""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from collections.abc import Mapping

from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import resolve_project_authz
from backend.core.authz.tenant_capabilities import has_tenant_capability
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.modules.ontology.source_writeback.review import (
    WritebackReview,
    build_review,
    review_lines,
)
from backend.modules.ontology.source_writeback.sends import connector_sends

_SCRIPTS = (".tsx", ".ts", ".jsx", ".js", ".mjs", ".html")
_OPERATION = re.compile(
    r"""\bapplyOperation(?:ById)?\b(?:\s*\(\s*["'`]([\w.-]+)["'`]\s*(?=,|\)))?"""
)
# Edits made without a named operation: nothing narrows them to fields.
_DYNAMIC = re.compile(
    r"\b(?:executeOperationRun|approveOperationRun|updateOperationRunTargetProperties|operation_type_id)\b|/operation-runs"
)
# A pattern that matches another site's links (``\/profile\/``) is not a call to Lodge.
_DIRECT = re.compile(
    r"\b(?:updateEntityProfile|patchEntityProfile|recordPropertyChange|update_entity_profile|record_entity_property_change)\b|/profile\b(?!\\)|/properties/[^/\s]+/changes"
)
# ``call`` reaches any SDK method, so an app importing it can run anything.
_ANY_CALL = re.compile(r"""\bimport\s*\{[^{};]*\bcall\b[^{};]*\}\s*from\s*["']@lodge/sdk["']""")
# Reading action definitions, usually to show what an action does before it runs.
_DEFINITIONS = re.compile(r"\b(?:listOperationTypes|getEntityOperations)\b")
# Running whichever action was read: ``applyOperation(action.name, ...)``.
_RUNS_DEFINITION = re.compile(
    r"""\bapplyOperation\s*\(\s*[^"'`,()]*\.\s*(?:name|id)\s*[,)]"""
    r"""|\bapplyOperationById\s*\(\s*[^"'`\s]"""
)
_NAMED_IMPORT = re.compile(r"\bimport\s*\{[^{};]*\}\s*from\b")
_LITERAL = re.compile(r"""(["'])((?:\\.|(?!\1)[^\\\n])*)\1|`([^`$\\]*)`""")
_TEMPLATE_HEAD = re.compile(r"`([^`$\\]*)\$\{")


def _references(
    files: Mapping[str, str], operations: list[OntologyOperationTypeDefinition]
) -> set[str] | None:
    """The operations an app can run, by name or id; ``None`` when they cannot be known.

    A call with a computed name (``applyOperation(name, ...)``) still names
    its operation somewhere in the app as text, so every literal that spells
    an operation counts. A name built at run time or fetched from Lodge
    cannot be found this way. Reading definitions alone does not hide a name:
    an app may read them to describe the operations it spells out.
    """
    scripts = {path: source for path, source in files.items() if path.endswith(_SCRIPTS)}
    names: set[str] = set()
    computed = False
    fetched = any(_DEFINITIONS.search(source) for source in scripts.values())
    if fetched and any(_RUNS_DEFINITION.search(source) for source in scripts.values()):
        return None
    for source in scripts.values():
        if _DIRECT.search(source) or _DYNAMIC.search(source) or _ANY_CALL.search(source):
            return None
        # A named SDK import is not an invocation. An alias still needs the full scan.
        source = _NAMED_IMPORT.sub(lambda m: m[0] if " as " in m[0] else "", source)
        for match in _OPERATION.finditer(source):
            if match[1]:
                names.add(match[1])
            else:
                computed = True
    if not computed:
        return names if names or not fetched else None
    refs = {ref for op in operations for ref in (op.name, str(op.id))}
    literals: set[str] = set()
    for source in scripts.values():
        for head in _TEMPLATE_HEAD.findall(source):
            if head and any(ref.startswith(head) for ref in refs):
                return None
        literals.update(m[2] if m[2] is not None else m[3] for m in _LITERAL.finditer(source))
    names |= refs & literals
    return names or None


def _fields(
    operations: list[OntologyOperationTypeDefinition], names: set[str]
) -> dict[str, set[str]] | None:
    fields: dict[str, set[str]] = defaultdict(set)
    found = set()
    for operation in operations:
        matches = names.intersection((operation.name, str(operation.id)))
        if not matches:
            continue
        found.update(matches)
        for effect in (operation.effect_schema or {}).get("effects") or []:
            if not isinstance(effect, dict):
                continue
            kind = effect.get("kind")
            if kind not in {
                "update_target_properties",
                "update_entity",
                "update_entity_state",
                "adjust_target_numeric_properties",
                "swap_entity_properties",
            }:
                continue
            target = operation.target_entity_type
            if kind == "swap_entity_properties" or effect.get("entity_ref") not in (None, "target"):
                target = ""
            props = effect.get(
                "adjustments" if kind == "adjust_target_numeric_properties" else "properties"
            )
            if isinstance(props, (dict, list)):
                fields[target].update(str(key) for key in props)
    return fields if found == names else None


def app_review(
    session: Session,
    project_id: uuid.UUID,
    user: AuthUser,
    files: Mapping[str, str] | None = None,
) -> WritebackReview | None:
    """``None`` for callers who never see source details; external apps have no saved source."""
    if user.public_app_viewer or user.principal_kind in {"public_app", "guest"}:
        return None
    auth = resolve_project_authz(session, project_id, user)
    if not auth or not auth.can("app.write"):
        return None
    if files is not None and _references(files, []) == set():
        # The app never edits a record, so there is nothing to check and no access to ask for.
        return WritebackReview(scope="app")
    scopes = user.granted_scopes
    if (
        scopes is not None and not {"read:entities", "read:connectors"}.issubset(scopes)
    ) or not all(
        auth.can(cap) for cap in ("ontology.data.read", "ontology.build.read", "connector.read")
    ):
        return WritebackReview(scope="restricted")
    operations: list[OntologyOperationTypeDefinition] = []
    if files is not None and auth.can("operation.type.read"):
        op = OntologyOperationTypeDefinition
        operations = list(
            session.exec(
                select(op).where(
                    op.project_id == project_id, op.status == "active", branch_scope_clause(op)
                )
            ).all()
        )
    names = _references(files, operations) if files is not None else None
    fields = _fields(operations, names) if names else None
    if names is not None and not names:
        fields = {}
    project = session.get(Project, project_id)
    tenant_id = project.tenant_id if project is not None else None
    review = build_review(
        session,
        project_id,
        tenant_id,
        fields,
        scope="project" if fields is None else "app",
        can_configure=has_tenant_capability(user, "tenant.ontology.manage", tenant_id=tenant_id)
        if tenant_id is not None
        else False,
    )
    # An app whose actions cannot be told apart is reviewed for the whole project.
    review.sends = connector_sends(
        session,
        [
            operation
            for operation in operations
            if fields is None or {operation.name, str(operation.id)} & (names or set())
        ],
    )
    return review


def workspace_review(
    session: Session, workspace: AppWorkspace, user: AuthUser
) -> WritebackReview | None:
    return app_review(session, workspace.project_id, user, workspace.source_files)


def warnings_of(review: WritebackReview | None) -> list[str]:
    return review_lines(review) if review is not None else []


def workspace_warnings(session: Session, workspace: AppWorkspace, user: AuthUser) -> list[str]:
    return warnings_of(workspace_review(session, workspace, user))
