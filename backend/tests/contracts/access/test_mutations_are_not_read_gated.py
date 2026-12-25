"""A mutating admin route must not be gated on a read-grade tenant capability.

This exists because it happened. The bulk `require_admin` conversion mapped each
admin domain to a manage capability and, for GET routes, to a read capability
where one existed. For `admin/audit` both entries were the same name, so four
audit-destination MUTATIONS -- create, update, delete, and test-send -- ended up
gated on `security.audit.read`.

Nothing caught it. Every tenant capability is held by `tenant_admin`, so no
population changed and the route population baseline was unmoved.
`test_capability_mutation_contract` pins grade-versus-`mutates` divergence inside
the CATALOG, not the route method against its gate. The damage would have arrived
later, with the first narrow tenant role anyone composed: a read-only auditor able
to redirect or delete the tenant's audit-export destinations, from a capability
whose name ends in ".read".

So the rule is checked at the route: if the decorator mutates, at least one of its
capability gates must be one that mutates.

``verify_project_access(capability=...)`` counts as a gate. It became one when
opening a project stopped meaning "holds every viewer capability", and the first
cut named each legacy write route's READ capability. Every built-in role holds
read grade, so again no population moved -- but a field role built to read
entities and not raw tables could then rewrite the ontology schema and delete
DataTables through capabilities whose names end in ".read".
"""

from __future__ import annotations

import ast
import hashlib
import pathlib

from backend.api.auth.tenant_capabilities import TENANT_CAPABILITY_GATES
from backend.core.authz.capabilities import CAPABILITY_SPECS, capability_mutates

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]
_SEARCH_ROOTS = ("backend/api", "backend/enterprise/api")
_MUTATING_METHODS = {"post", "put", "patch", "delete"}

# HTTP method is NOT a reliable mutation signal in this codebase: POST is used
# for queries whose filters do not fit in a query string (geometry, entity-id
# lists, time windows). So this is a ratchet over today's accepted set rather than
# an absolute rule -- a NEW entry has to be justified in review, which is what
# would have stopped the audit-destination case.
#
# SHRINK ONLY. Grouped by why each is accepted:
ALLOWED: frozenset[str] = frozenset(
    {
        # POST-as-query. These read; the verb is only carrying a request body.
        # Checks existing service grants; never creates a binding or executes a step.
        "backend/api/connectors/requirements.py:check_step_access",
        "backend/api/network/geo.py:post_geo_region_select",
        "backend/api/network/geo.py:post_geo_structures",
        "backend/api/network/geo_tracks.py:post_geo_tracks",
        "backend/api/network/geo_tracks.py:post_geo_space_time_search",
        "backend/api/network/geo_object_states.py:post_geo_object_states",
        "backend/api/network/geo_object_state_history.py:post_geo_object_state_history",
        "backend/api/workspaces/app.py:fetch_for_app",
        "backend/api/workspaces/address_search.py:search_app_addresses",
        # Body-carried entity ids/property selections only; these return governed
        # read results and disclosure audit, not ontology mutations.
        # The body supplies input references and a drill path for a read-only aggregate.
        "backend/api/ontology/value_breakdown.py:value_breakdown",
        "backend/api/ontology/dependencies.py:read_dependencies",
        "backend/api/ontology/entity_relationships_batch.py:batch_entity_relationships",
        "backend/api/ontology/entity_batch.py:batch_entity_timeseries_snapshot",
        "backend/api/ontology/identifier_resolve.py:resolve_identifiers",
        "backend/api/ontology/relationship_traverse.py:traverse_relationships",
        "backend/api/ontology/entity_query.py:batch_entities",
        # The GET handler also accepts POST to carry an explicit related cohort;
        # it still only reads entities and records required disclosure audit.
        "backend/api/ontology/entity_query.py:page_entities",
        # Genuine mutations deliberately held at read grade, each reasoned when it
        # was migrated. Every one of these would become admin-only in practice at
        # write grade, because storage_project_role collapses member/viewer/editor
        # to the stored role "viewer" -- which locks members out.
        # Records the caller's own approval of an external agent app (an OAuth
        # grant), not project content. The key the app receives acts as the
        # caller, confined to that project and the approved scopes, so every write
        # it makes is still gated by the caller's own capabilities route by route.
        "backend/api/oauth/routes.py:authorize_decision",
        # The project-read check confines the tenant. The actual mutation gate is
        # tenant.integration.manage, checked against that tenant inside the route.
        "backend/api/connectors/accounts.py:update_policy",
        # An owner may erase their own credential after a project-role downgrade.
        # Other callers need tenant.integration.manage on the confined tenant.
        "backend/api/connectors/accounts.py:revoke_account",
        # Deleting a login follows the same rule as revoking it: an owner may
        # delete their own; anyone else needs tenant.integration.manage.
        "backend/api/connectors/accounts.py:remove_account",
        # Cancels a background job the caller owns. Ownership is the real
        # authority and the route checks it; the capability matches the create and
        # read routes of the same workflow so a member can stop their own job.
        "backend/api/network/geo_tracks.py:cancel_geo_space_time_search",
        # Dispatches on an `action` body field, and one action ("call") invokes an
        # agent tool -- which could mutate. It is read-gated because the
        # invocation context pins `permission_mode="deny"`, so any tool that
        # declares a mutation has its approval automatically refused and cannot
        # proceed. Accepted, but noted precisely: the safety here rests on that
        # one parameter rather than on the capability, so a future change that
        # relaxes the permission mode has to revisit the gate too.
        "backend/api/workspaces/app_capabilities.py:app_capabilities",
        # Guest record links are gated on the tenant capability tenant.user.manage
        # (the route dependency); the project read check is an additional
        # requirement that the administrator can see the record being linked.
        "backend/api/admin_guests.py:link_record",
        # POST-as-query: full-text and RAG search over documents the caller may read.
        "backend/api/search/__init__.py:search_documents",
        "backend/api/search/__init__.py:rag_query",
        # The caller's own state, never another member's or the project's content:
        # which DataTable revision they are viewing, their notification subscription,
        # and their own agent conversations (agent.use is the authority to hold one).
        "backend/api/data_tables/checkouts.py:set_table_checkout",
        "backend/api/data_tables/checkouts.py:clear_table_checkout",
        "backend/api/notifications/subscriptions.py:create_mine",
        "backend/api/research/conversations.py:create_conversation",
        "backend/api/research/conversations.py:update_conversation",
        "backend/api/research/messages.py:resume_conversation_goal",
        "backend/api/research/messages.py:clear_conversation_context",
        "backend/api/research/messages.py:delete_conversation",
        # Saving a gallery view creates the caller's own row. Changing or archiving
        # another member's view requires asset.write.content inside the route.
        "backend/api/assets/collections.py:create_collection",
        # Member workflows the product UI offers to every member with no write
        # capability, so a write gate here locks members out. Each still
        # requires the read capability for what it touches. "Open in spreadsheet"
        # creates the workbook a member reads a table through; quality "Run now"
        # recomputes rule results without changing the asset; glossary terms are
        # classification annotations, attached from the asset info page.
        "backend/api/spreadsheet_workspace/crud/create.py:create_spreadsheet_workspace",
        "backend/api/assets/quality.py:run_asset_quality",
        "backend/api/assets/terms.py:attach_asset_term",
        "backend/api/assets/terms.py:detach_asset_term",
        # Connector management, held with the connector routes above. purge-data
        # is not here: deleting synced content requires asset.write.content.
        "backend/api/connectors/preview.py:create_sync_preview",
        "backend/api/connectors/preview.py:mark_failed_as_skipped",
    }
)


def _mutating_method(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    for dec in node.decorator_list:
        call = dec if isinstance(dec, ast.Call) else None
        func = call.func if call else dec
        if isinstance(func, ast.Attribute) and func.attr in _MUTATING_METHODS:
            return func.attr
    return None


def _gate_capabilities(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    out: list[str] = []
    for sub in ast.walk(node):
        if not isinstance(sub, ast.Call):
            continue
        callee = getattr(sub.func, "id", None) or getattr(sub.func, "attr", None)
        if callee not in TENANT_CAPABILITY_GATES | {
            "verify_project_capability",
            "verify_project_access",
        }:
            continue
        # positional for verify_project_capability, first arg for the factory,
        # the capability= keyword for verify_project_access
        args = list(sub.args)
        for kw in sub.keywords:
            if kw.arg in {"required_capability", "capability"}:
                args.append(kw.value)
        for arg in args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                if arg.value in CAPABILITY_SPECS:
                    out.append(arg.value)
    return out


def _retirement_metadata_is_read_only(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    if len(node.decorator_list) > 1 or node.args.vararg or node.args.kwarg:
        return False
    for decorator in node.decorator_list:
        if (
            not isinstance(decorator, ast.Call)
            or not isinstance(decorator.func, ast.Attribute)
            or not isinstance(decorator.func.value, ast.Name)
            or decorator.func.value.id != "router"
            or decorator.func.attr not in _MUTATING_METHODS
            or any(kw.arg == "dependencies" for kw in decorator.keywords)
            or any(
                isinstance(part, ast.Call) and part is not decorator for part in ast.walk(decorator)
            )
        ):
            return False
    for argument in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]:
        if argument.annotation is not None and any(
            isinstance(part, (ast.Call, ast.Subscript)) for part in ast.walk(argument.annotation)
        ):
            return False
    for default in [*node.args.defaults, *node.args.kw_defaults]:
        if default is None:
            continue
        if (
            not isinstance(default, ast.Call)
            or not isinstance(default.func, ast.Name)
            or default.func.id != "Depends"
            or default.keywords
            or len(default.args) != 1
            or not isinstance(default.args[0], ast.Name)
            or default.args[0].id != "get_current_user"
        ):
            return False
    return True


def _is_read_only_retirement(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """Only a capability-check prelude followed by unconditional literal 410.

    Reject other statements and nested calls, including commits hidden in a
    capability argument, session factory or exception detail.
    """
    if not _retirement_metadata_is_read_only(node):
        return False
    body = node.body
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        if isinstance(body[0].value.value, str):
            body = body[1:]
    if len(body) != 2 or not isinstance(body[0], ast.With) or not isinstance(body[1], ast.Raise):
        return False
    prelude, terminal = body
    if terminal.cause is not None or not isinstance(terminal.exc, ast.Call):
        return False
    exception = terminal.exc
    if not isinstance(exception.func, ast.Name) or exception.func.id != "HTTPException":
        return False
    values = {
        kw.arg: kw.value.value for kw in exception.keywords if isinstance(kw.value, ast.Constant)
    }
    if (
        exception.args
        or len(exception.keywords) != 2
        or set(values) != {"status_code", "detail"}
        or not isinstance(values["status_code"], int)
        or values["status_code"] != 410
        or not isinstance(values["detail"], str)
        or len(prelude.items) != 1
    ):
        return False
    context = prelude.items[0]
    if (
        not isinstance(context.context_expr, ast.Call)
        or not isinstance(context.context_expr.func, ast.Name)
        or context.context_expr.func.id != "get_session"
        or context.context_expr.args
        or context.context_expr.keywords
        or not isinstance(context.optional_vars, ast.Name)
        or not prelude.body
    ):
        return False
    for statement in prelude.body:
        if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
            return False
        call = statement.value
        if (
            not isinstance(call.func, ast.Name)
            or call.func.id != "verify_project_capability"
            or not call.args
            or not isinstance(call.args[0], ast.Name)
            or call.args[0].id != context.optional_vars.id
            or any(kw.arg not in {"required_capability", "detail"} for kw in call.keywords)
        ):
            return False
        for argument in [*call.args, *(kw.value for kw in call.keywords)]:
            if any(
                not isinstance(part, (ast.Name, ast.Attribute, ast.Constant, ast.Load))
                for part in ast.walk(argument)
            ):
                return False
    return True


def _reviewed_live_source_read(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """This POST is a lookup; any behavioral edit requires a fresh review."""
    reviewed = ((node, "d9379267f6876e4dcbe695c8a64904e12b6dc6f75d762ba4e3c4a3f2aaa3e929"),)
    for path, name, expected in (
        (
            "backend/core/connectors/providers/google_drive/live_selection.py",
            "file_in_selection",
            "a573dddfc49fd0c5567ddbd64516883d7056c53254770df5fdb82183874e0b1c",
        ),
        (
            "backend/core/connectors/providers/google_drive/sheets_writeback.py",
            "_read",
            "c6da0c70e80bd6261c5534936541c186c9e48f77633ebb6c3909f7402d4b3d18",
        ),
    ):
        tree = ast.parse((_REPO_ROOT / path).read_text())
        function = next(
            (item for item in tree.body if isinstance(item, ast.FunctionDef) and item.name == name),
            None,
        )
        if function is None:
            return False
        reviewed += ((function, expected),)
    return all(
        hashlib.sha256(ast.unparse(function).encode()).hexdigest() == expected
        for function, expected in reviewed
    )


def test_live_source_post_requires_a_fresh_review_after_behavior_changes() -> None:
    path = _REPO_ROOT / "backend/api/tables/live_source.py"
    tree = ast.parse(path.read_text())
    node = next(
        item
        for item in tree.body
        if isinstance(item, ast.FunctionDef) and item.name == "read_live_source_row"
    )
    assert _reviewed_live_source_read(node)
    node.body.append(ast.parse("raise RuntimeError('changed')").body[0])
    assert not _reviewed_live_source_read(node)


def test_no_new_mutating_route_is_gated_on_a_read_grade_capability() -> None:
    offenders: list[str] = []
    checked = 0
    for root in _SEARCH_ROOTS:
        for path in sorted((_REPO_ROOT / root).rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            try:
                tree = ast.parse(path.read_text())
            except SyntaxError:  # pragma: no cover
                continue
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                method = _mutating_method(node)
                if method is None:
                    continue
                caps = _gate_capabilities(node)
                if not caps:
                    continue
                checked += 1
                if any(capability_mutates(cap) for cap in caps):
                    continue
                if _is_read_only_retirement(node):
                    continue
                key = f"{path.relative_to(_REPO_ROOT)}:{node.name}"
                if (
                    key == "backend/api/tables/live_source.py:read_live_source_row"
                    and _reviewed_live_source_read(node)
                ):
                    continue
                # The addressee can consent to or decline using their own login.
                # Fulfillment separately revalidates the asker's write and policy gates.
                # test_connector_login_requests exercises recipient, ownership and revocation.
                if key in {
                    "backend/api/connectors/login_requests.py:fulfill_login_request",
                    "backend/api/connectors/login_requests.py:decline_login_request",
                }:
                    assert "flow.require_recipient(row, user_id)" in ast.unparse(node)
                    continue
                if key in ALLOWED:
                    continue
                offenders.append(f"{key} ({method.upper()}) -> {sorted(set(caps))}")
    assert checked, "found no gated mutating routes; the walk is wrong"
    assert not offenders, (
        "These routes use a mutating verb but every capability they gate on is "
        "read-only, and they are not in the accepted set. Every built-in role holds "
        "read grade, so this is invisible until someone composes a narrow role -- "
        "and then that role can write through a name that says it only reads. If "
        "the route is really a query with a body, add it to ALLOWED with that "
        f"reason; if it mutates, give it a capability that says so: {offenders}"
    )


def test_the_accepted_set_has_no_stale_entries() -> None:
    """An entry that no longer matches would quietly stop the ratchet biting."""
    live: set[str] = set()
    for root in _SEARCH_ROOTS:
        for path in sorted((_REPO_ROOT / root).rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            try:
                tree = ast.parse(path.read_text())
            except SyntaxError:  # pragma: no cover
                continue
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if _mutating_method(node) is None:
                    continue
                caps = _gate_capabilities(node)
                if caps and not any(capability_mutates(cap) for cap in caps):
                    live.add(f"{path.relative_to(_REPO_ROOT)}:{node.name}")
    stale = sorted(ALLOWED - live)
    assert not stale, (
        "These are accepted as mutating-but-read-gated, but no longer match. "
        f"Remove them so the ratchet keeps biting: {stale}"
    )
