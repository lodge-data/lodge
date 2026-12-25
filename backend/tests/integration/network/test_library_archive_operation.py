"""Operation archives use current domain policy and preserve exact stored evidence."""

import hashlib
import io
import json
import uuid
import zipfile

import pytest
from fastapi import HTTPException

from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.ontology.branch_scope import current_project_branch_id, project_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationEvent
from backend.models.project_branches import ProjectBranch
from backend.models.projects.members import ProjectMember
from backend.modules.assets import AssetKind
from backend.modules.library.transfers.archive_io import ArchiveWriter
from backend.modules.library.transfers.archive_operation import export_operation
from backend.modules.ontology.operations.input_snapshots import load_verified_input_snapshot
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.api.operations.test_operation_input_snapshot_read import _executed_run
from backend.tests.integration.network.test_library_archive_conversation import (
    archive_actor as archive_actor,
)
from backend.tests.support.guest_access import define_dimension, owner_role

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _archive(session, project, source, actor, checkpoint=lambda: None):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        writer = ArchiveWriter(archive, checkpoint)
        receipt = export_operation(session, project.id, source.id, actor, "operation", writer)
    with zipfile.ZipFile(output) as archive:
        content = {name: archive.read(name) for name in archive.namelist()}
    return content, receipt


def test_original_snapshot_result_policy_and_all_audit_events_are_complete(
    db_session, project, admin_user, archive_actor, monkeypatch
):
    source, _ = _executed_run(db_session, project, admin_user, monkeypatch)
    snapshot, _ = load_verified_input_snapshot(db_session, source)
    expected_snapshot = snapshot.snapshot.encode("utf-8")
    original_result = dict(source.result)
    full_value = "完整 decision evidence\n" * 20000
    events = [
        OntologyOperationEvent(
            operation_run_id=source.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            kind="correction",
            actor_user_id=admin_user.id,
            payload={"ordinal": number, "full_value": full_value if number == 125 else str(number)},
        )
        for number in range(205)
    ]
    db_session.add_all(events)
    db_session.flush()
    expected_events = {str(event.id) for event in events}
    content, receipt = _archive(db_session, project, source, archive_actor)
    original = content["operation/input-snapshot.original.json"]
    assert original == expected_snapshot
    assert hashlib.sha256(original).hexdigest() == original_result["graph_snapshot_sha256"]
    record = json.loads(content["operation/record.json"])
    assert record["result"] == original_result
    assert record["operation_type_revision_id"] == str(source.operation_type_revision_id)
    revisions = json.loads(content["operation/policy-revisions.json"])
    assert revisions and revisions[0]["definition_sha256"]
    actual = json.loads(content["operation/events.json"])
    assert expected_events <= {event["id"] for event in actual}
    assert (
        next(event for event in actual if event["payload"].get("ordinal") == 125)["payload"][
            "full_value"
        ]
        == full_value
    )
    assert {ref["type"] for ref in receipt["references"]} == {
        "ontology_operation",
        "entity",
        "relationship",
    }


def test_current_hidden_snapshot_property_refuses_complete_archive(
    db_session, project, admin_user, normal_user, archive_actor, monkeypatch
):
    source, _ = _executed_run(db_session, project, admin_user, monkeypatch, restricted=True)
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            tenant_id=project.tenant_id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=project.tenant_id),
        )
    )
    db_session.flush()
    actor = AuthUser(
        user_id=str(normal_user.id),
        email=normal_user.email,
        display_name=normal_user.display_name,
        tenant_id=normal_user.tenant_id,
    )
    with principal_scope(AccessPrincipal("user", actor.user_id)):
        with pytest.raises(HTTPException) as refused:
            _archive(db_session, project, source, actor)
    assert refused.value.status_code in (403, 404)
    assert "4200" not in str(refused.value.detail)


def test_corrupt_snapshot_digest_is_refused_without_echoing_original_values(
    db_session, project, admin_user, archive_actor, monkeypatch
):
    source, _ = _executed_run(db_session, project, admin_user, monkeypatch)
    source.result = {**source.result, "graph_snapshot_sha256": "0" * 64}
    db_session.add(source)
    db_session.flush()
    with pytest.raises(HTTPException) as refused:
        _archive(db_session, project, source, archive_actor)
    assert refused.value.status_code == 409
    assert "4200" not in str(refused.value.detail)


def test_cancellation_interrupts_operation_evidence_stream(
    db_session, project, admin_user, archive_actor, monkeypatch
):
    source, _ = _executed_run(db_session, project, admin_user, monkeypatch)
    checks = 0

    class Cancelled(Exception):
        pass

    def cancel():
        nonlocal checks
        checks += 1
        if checks == 5:
            raise Cancelled

    with pytest.raises(Cancelled):
        _archive(db_session, project, source, archive_actor, cancel)
    assert checks == 5


def test_recorded_branch_is_preserved_and_restored_for_complete_export(
    db_session, project, admin_user, archive_actor, monkeypatch
):
    branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Recorded operation evidence",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.flush()
    branch_id = branch.id
    with project_branch_scope(branch_id):
        source, _ = _executed_run(db_session, project, admin_user, monkeypatch)
    assert current_project_branch_id() is None
    content, _ = _archive(db_session, project, source, archive_actor)
    assert json.loads(content["operation/record.json"])["project_branch_id"] == str(branch_id)
    assert content["operation/input-snapshot.original.json"]
    assert current_project_branch_id() is None


def test_current_property_requirement_is_rechecked_after_operation_content_streams(
    db_session, project, admin_user, normal_user, archive_actor, monkeypatch
):
    from backend.api.ontology.operation_graph_visibility import graph_snapshot_ids

    source, _ = _executed_run(db_session, project, admin_user, monkeypatch)
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            tenant_id=project.tenant_id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=project.tenant_id),
        )
    )
    db_session.flush()
    actor = AuthUser(
        user_id=str(normal_user.id),
        email=normal_user.email,
        display_name=normal_user.display_name,
        tenant_id=normal_user.tenant_id,
    )
    entities, _, valid = graph_snapshot_ids(source)
    assert valid
    parameter = db_session.get(Entity, (entities - {source.target_entity_id}).pop())
    assert parameter is not None
    with principal_scope(AccessPrincipal("user", actor.user_id)):
        _archive(db_session, project, source, actor)
    defined = define_dimension(db_session, project, "archive-stream", ["allowed"])
    original_rows = ArchiveWriter.rows
    changed = False

    def rows(writer, path, values, *, array=True):
        nonlocal changed
        original_rows(writer, path, values, array=array)
        if path.endswith("/events.json"):
            with principal_scope(AccessPrincipal("user", archive_actor.user_id)):
                with owner_role(db_session):
                    set_rule_properties(
                        db_session,
                        project.id,
                        AssetKind.ENTITY,
                        parameter.id,
                        uuid.uuid4(),
                        {
                            "value": AccessRequirements(
                                frozenset(
                                    {
                                        ScopeRequirement(
                                            defined.dimension, frozenset({defined.keys["allowed"]})
                                        )
                                    }
                                )
                            )
                        },
                    )
                    db_session.flush()
                changed = True

    monkeypatch.setattr(ArchiveWriter, "rows", rows)
    with principal_scope(AccessPrincipal("user", actor.user_id)):
        with pytest.raises(HTTPException) as refused:
            _archive(db_session, project, source, actor)
    assert changed
    assert refused.value.status_code in (403, 404)
    assert "4200" not in str(refused.value.detail)
