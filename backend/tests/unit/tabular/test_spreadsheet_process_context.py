import pickle
import uuid
from types import SimpleNamespace

from backend.core.agent.pipeline_read_evidence import ReadEvidence, restored_read_evidence
from backend.core.agent.supervised_reads.process_context import (
    capture_reader_context,
    restored_reader_context,
)
from backend.core.auth.acting_credential import acting_credential, acting_credential_scope
from backend.core.auth.api_key_origin import api_key_origin_scope
from backend.core.auth.base import AuthUser
from backend.core.auth.request_identity import verified_http_caller_scope
from backend.core.db.statement_budget import statement_budget
from backend.core.middleware.library_context import (
    library_destination_scope,
    library_folder_scope,
    library_owner_scope,
)
from backend.core.middleware.principal_context import (
    AccessPrincipal,
    principal_scope,
    request_principal_scope,
)
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.middleware.tenant_read_context import TenantRead, set_tenant_read
from backend.core.middleware.view_as_context import ViewAs, view_as_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.permissions.disclosure import public_disclosure


def test_reader_context_preserves_restricted_caller_and_evidence():
    user_id, tenant, project, branch, folder, key_id = (uuid.uuid4() for _ in range(6))
    caller = AuthUser(
        user_id=str(user_id),
        email="reader@example.test",
        display_name="Reader",
        tenant_id=tenant,
        public_app_viewer=True,
        granted_project_ids=[project],
        api_key_id=key_id,
        delegated_project_authority=True,
    )
    principal = AccessPrincipal("user", str(user_id), viewer_project_id=project)
    evidence = ReadEvidence(SimpleNamespace(id=project), None, user_id, "call", "reader")
    view = ViewAs(uuid.uuid4(), project, user_id, "member")
    tenant_read = TenantRead(user_id, "project.read")
    with (
        request_principal_scope(),
        principal_scope(principal),
        tenant_scope(tenant),
        verified_http_caller_scope(caller),
        acting_credential_scope(caller),
        view_as_scope(view),
        selected_branch_scope(branch),
        api_key_origin_scope([key_id]),
        library_folder_scope(folder),
        library_destination_scope("personal"),
        library_owner_scope(user_id),
        statement_budget(statement_ms=1000, total_seconds=60, idle_transaction_ms=500),
        restored_read_evidence(evidence),
        public_disclosure([project]),
    ):
        set_tenant_read(tenant_read)
        snapshot = pickle.loads(pickle.dumps(capture_reader_context()))

    with restored_reader_context(snapshot):
        restored = capture_reader_context()
        assert restored == snapshot
        assert restored["acting"].public_app_viewer is True
        assert restored["acting"].delegated_project_authority is True
        assert restored["acting"].api_key_id == key_id
        assert restored["budget"].statement_ms == 1000
        assert restored["budget"].idle_transaction_ms == 500
        assert restored["evidence"].project.id == project
        assert restored["public_sources"] == (project,)


def test_reader_context_keeps_a_credential_before_its_principal_is_selected():
    user_id, tenant, project = (uuid.uuid4() for _ in range(3))
    caller = AuthUser(
        user_id=str(user_id),
        email="reader@example.test",
        display_name="Reader",
        tenant_id=tenant,
        granted_project_ids=[project],
    )
    principal = AccessPrincipal("user", str(user_id))
    with principal_scope(None), acting_credential_scope(caller):
        snapshot = pickle.loads(pickle.dumps(capture_reader_context()))
    with restored_reader_context(snapshot), principal_scope(principal):
        credential = acting_credential(principal)
        assert credential is not None
        assert credential.granted_project_ids == [project]
