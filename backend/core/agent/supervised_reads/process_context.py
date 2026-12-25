"""Carry the caller's authority and read evidence into an isolated reader."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from typing import Any

from backend.core.agent.pipeline_read_evidence import current_evidence, restored_read_evidence
from backend.core.auth.acting_credential import acting_credential_scope, capture_acting_credential
from backend.core.auth.api_key_origin import api_key_origin_scope, current_api_key_origin
from backend.core.auth.request_identity import verified_http_caller_scope
from backend.core.db.statement_budget import capture_statement_budget, restored_statement_budget
from backend.core.middleware.library_context import (
    get_library_destination,
    get_library_folder,
    get_library_owner,
    library_destination_scope,
    library_folder_scope,
    library_owner_scope,
)
from backend.core.middleware.principal_context import (
    get_access_principal,
    in_http_request,
    principal_scope,
    request_principal_scope,
)
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.core.middleware.tenant_read_context import get_tenant_read, set_tenant_read
from backend.core.middleware.view_as_context import active_view_as, view_as_scope
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.modules.permissions.disclosure import (
    is_public_disclosure,
    public_disclosure,
    public_source_projects,
)


def capture_reader_context() -> dict[str, Any]:
    principal = get_access_principal()
    return {
        "principal": principal,
        "tenant": get_tenant_id(),
        "acting": capture_acting_credential(),
        "http": in_http_request(),
        "tenant_read": get_tenant_read(),
        "view_as": active_view_as(),
        "branch": current_project_branch_id(),
        "api_key_origin": current_api_key_origin(),
        "library_folder": get_library_folder(),
        "library_destination": get_library_destination(),
        "library_owner": get_library_owner(),
        "budget": capture_statement_budget(),
        "evidence": current_evidence(),
        "public_sources": public_source_projects() if is_public_disclosure() else None,
    }


@contextmanager
def restored_reader_context(context: dict[str, Any]) -> Iterator[None]:
    with ExitStack() as stack:
        if context["http"]:
            stack.enter_context(request_principal_scope())
        stack.enter_context(tenant_scope(context["tenant"]))
        stack.enter_context(principal_scope(context["principal"]))
        stack.enter_context(verified_http_caller_scope(None))
        if context["acting"] is not None:
            stack.enter_context(acting_credential_scope(context["acting"]))
        stack.enter_context(view_as_scope(context["view_as"]))
        stack.enter_context(selected_branch_scope(context["branch"]))
        stack.enter_context(api_key_origin_scope(context["api_key_origin"]))
        stack.enter_context(library_folder_scope(context["library_folder"]))
        stack.enter_context(library_destination_scope(context["library_destination"]))
        stack.enter_context(library_owner_scope(context["library_owner"]))
        stack.enter_context(restored_statement_budget(context["budget"]))
        stack.enter_context(restored_read_evidence(context["evidence"]))
        if context["public_sources"] is not None:
            stack.enter_context(public_disclosure(context["public_sources"]))
        previous_read = get_tenant_read()
        set_tenant_read(context["tenant_read"])
        try:
            yield
        finally:
            set_tenant_read(previous_read)
