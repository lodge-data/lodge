"""Copying content cannot manufacture trusted grant or classification inputs."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.middleware.library_context import library_folder_scope
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.service_accounts import ServiceAccount
from backend.models.workspaces.app import AppWorkspace
from backend.modules.assets import AssetKind
from backend.modules.library import operations
from backend.modules.library.transfers.copy_configuration import (
    clone_configuration,
    copy_input_scope,
)
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    ClassificationScope,
    FieldValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
    RecordSelector,
    RelatedValues,
    RelationshipStep,
)
from backend.tests.support.data_access import access_fixture as access_fixture


def _user(f):
    return AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )


def _rule(session, f, *, classification=False):
    definition = (
        ClassificationRule(
            selector=RecordSelector(asset_kinds=frozenset({AssetKind.APP_WORKSPACE})),
            scopes=(
                ClassificationScope(
                    dimension_id=f.dimension, values=FieldValues(path=("description",))
                ),
            ),
        )
        if classification
        else GrantRule(
            selector=PrincipalSelector(source="linked_entity"),
            scopes=(
                GrantScope(
                    dimension_id=f.dimension,
                    values=RelatedValues(
                        path=(
                            RelationshipStep(
                                domain="lineage",
                                relationship_type="derived_from",
                                direction="incoming",
                            ),
                        ),
                        value=FieldValues(path=("description",)),
                    ),
                ),
            ),
        )
    )
    create_rule(
        session,
        f.project,
        Actor(uuid.UUID(f.principal.principal_id), administrator=True),
        name="Protected copied input",
        rule=definition,
    )
    session.commit()


def test_actual_human_copy_requires_current_grant_input_authority(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    user = _user(f)
    with tenant_scope(f.tenant), Session(owner_engine) as owner:
        root = operations.project_root(owner, f.project)
        source = AppWorkspace(
            project_id=f.project,
            tenant_id=f.tenant,
            name="Original",
            description="first",
            source_files={"main.ts": "full source"},
        )
        owner.add(source)
        owner.commit()
        source_id = source.id
        _rule(owner, f)
    try:
        with tenant_scope(f.tenant), principal_scope(f.principal), library_folder_scope(root):
            with Session(engine) as session, pytest.raises(DBAPIError) as denied:
                clone_configuration(
                    session,
                    f.project,
                    source_id,
                    AssetKind.APP_WORKSPACE,
                    user,
                    uuid.uuid4(),
                    lambda: None,
                )
            assert denied.value.orig.pgcode == "42501"
            with Session(owner_engine) as owner:
                owner.execute(
                    text(
                        "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,"
                        "holder_kind,holder_id,may_grant) VALUES(:t,:p,:d,'user',:u,true)"
                    ),
                    {"t": f.tenant, "p": f.project, "d": f.dimension, "u": user.user_id},
                )
                owner.commit()
            with Session(engine) as session:
                target, _ = clone_configuration(
                    session,
                    f.project,
                    source_id,
                    AssetKind.APP_WORKSPACE,
                    user,
                    uuid.uuid4(),
                    lambda: None,
                )
                assert target.description == "first" and target.source_files == {
                    "main.ts": "full source"
                }
                session.rollback()
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM access_rules WHERE project_id=:p"), {"p": f.project}
            )


@pytest.mark.parametrize("classification", [False, True])
def test_machine_copy_scope_does_not_borrow_human_governance_authority(
    engine,
    owner_engine,
    access_fixture,
    classification,
):
    f = access_fixture
    machine_id, target_id = uuid.uuid4(), uuid.uuid4()
    with tenant_scope(f.tenant), Session(owner_engine) as owner:
        root = operations.project_root(owner, f.project)
        owner.add(
            ServiceAccount(
                id=machine_id,
                tenant_id=f.tenant,
                name="Copy worker",
                created_by=uuid.UUID(f.principal.principal_id),
            )
        )
        owner.commit()
        _rule(owner, f, classification=classification)
    machine = _user(f).model_copy(
        update={"principal_kind": "service_account", "user_id": str(machine_id)}
    )
    try:
        with (
            tenant_scope(f.tenant),
            # A key confined to one project reads that project without membership.
            principal_scope(
                AccessPrincipal("service_account", str(machine_id), viewer_project_id=f.project)
            ),
            library_folder_scope(root),
        ):
            with Session(engine) as session:
                if not classification:
                    with pytest.raises(DBAPIError) as denied:
                        with copy_input_scope(
                            session, f.project, machine, "app_workspace", target_id
                        ):
                            session.add(
                                AppWorkspace(
                                    id=target_id,
                                    project_id=f.project,
                                    tenant_id=f.tenant,
                                    name="Copy",
                                    description="first",
                                )
                            )
                            session.flush()
                    assert denied.value.orig.pgcode == "42501"
                else:
                    with copy_input_scope(session, f.project, machine, "app_workspace", target_id):
                        session.add(
                            AppWorkspace(
                                id=target_id,
                                project_id=f.project,
                                tenant_id=f.tenant,
                                name="Unreviewed copy",
                                description="first",
                            )
                        )
                        session.flush()
                    # A classification-only insert is persisted but remains
                    # unreviewed and invisible; copying is not its approval.
                    session.commit()
                    assert session.get(AppWorkspace, target_id) is None
                    with Session(owner_engine) as owner:
                        assert owner.get(AppWorkspace, target_id) is not None
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM access_rules WHERE project_id=:p"), {"p": f.project}
            )
            connection.execute(text("DELETE FROM app_workspaces WHERE id=:i"), {"i": target_id})
            connection.execute(text("DELETE FROM service_accounts WHERE id=:i"), {"i": machine_id})
