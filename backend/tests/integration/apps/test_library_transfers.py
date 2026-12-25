"""Transfer admission is immutable, exact-input bound and private to its owner."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.middleware.library_context import library_folder_scope
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.assets.library_transfers import LibraryTransfer, LibraryTransferEntry
from backend.models.base import utcnow
from backend.models.documents.documents import Document
from backend.modules.library import operations as library
from backend.modules.library.authorization import authorize_call
from backend.modules.library.operations import project_root
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture


def rejected(session: Session, statement: str, params: dict, code: str = "42501") -> None:
    with pytest.raises(DBAPIError) as error, session.begin_nested():
        session.execute(text(statement), params)
    assert error.value.orig.pgcode == code


def test_transfer_inputs_and_artifact_state_cannot_be_forged_by_runtime_sql(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with Session(owner_engine) as owner:
        owner.execute(
            text("UPDATE users SET tenant_id=:tenant WHERE id=CAST(:id AS uuid)"),
            {"tenant": f.tenant, "id": f.principal.principal_id},
        )
        root = project_root(owner, f.project)
        owner.commit()
    actor = AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )
    request = {
        "operation": "copy",
        "items": [{"type": "folder", "id": str(root)}],
        "binding": {"user": {"principal_kind": "user", "user_id": actor.user_id}},
    }
    params = {"project": f.project, "id": uuid.uuid4(), "request": json.dumps(request)}
    create = "SELECT lodge_library_transfer_create(:project,:id,CAST(:request AS jsonb))"
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        rejected(session, create, params)
        authorize_call(session, actor, "transfer_create", params)
        rejected(session, create, {**params, "id": uuid.uuid4()})
        rejected(
            session, create, {**params, "request": json.dumps({**request, "operation": "download"})}
        )
        assert session.execute(text(create), params).scalar_one() == params["id"]
        session.commit()
        row = session.execute(
            text("SELECT state,request,archive_key FROM library_transfers WHERE id=:id"), params
        ).one()
        assert row.state == "queued" and row.request == request and row.archive_key is None
        for assignment in [
            "state='succeeded'",
            "archive_key='another/tenant/private.zip'",
            "request='{}'::jsonb",
            "cancel_requested=true",
        ]:
            changed = session.execute(
                text(f"UPDATE library_transfers SET {assignment} WHERE id=:id"), params
            )
            assert changed.rowcount == 0
        control = {"project": f.project, "id": params["id"]}
        cancel = "SELECT lodge_library_transfer_cancel(:project,:id)"
        rejected(session, cancel, control)
        authorize_call(session, actor, "transfer_cancel", control)
        session.execute(text(cancel), control)
        session.commit()
        assert session.execute(
            text("SELECT state,cancel_requested FROM library_transfers WHERE id=:id"), params
        ).one() == ("cancelled", True)
        rejected(session, create, params)
    with Session(owner_engine) as owner:
        other = uuid.uuid4()
        owner.add(
            User(
                id=other,
                email=f"other-{other}@example.test",
                display_name="Other",
                tenant_id=f.tenant,
                is_active=True,
            )
        )
        owner.commit()
    try:
        second = AuthUser(
            user_id=str(other), email="other@example.test", display_name="Other", tenant_id=f.tenant
        )
        with (
            tenant_scope(f.tenant),
            principal_scope(AccessPrincipal("user", str(other))),
            Session(engine) as session,
        ):
            assert (
                session.execute(
                    text("SELECT id FROM library_transfers WHERE id=:id"), params
                ).first()
                is None
            )
            authorize_call(session, second, "transfer_cancel", control)
            rejected(session, cancel, control, "42704")
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text("DELETE FROM users WHERE id=:id"), {"id": other})


def test_signed_transfer_admission_cannot_substitute_another_viewer(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with Session(owner_engine) as owner:
        owner.execute(
            text("UPDATE users SET tenant_id=:tenant WHERE id=CAST(:id AS uuid)"),
            {"tenant": f.tenant, "id": f.principal.principal_id},
        )
        owner.commit()
    actor = AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )
    params = {
        "project": f.project,
        "id": uuid.uuid4(),
        "request": json.dumps(
            {
                "operation": "copy",
                "items": [{"type": "folder", "id": str(uuid.uuid4())}],
                "binding": {"user": {"principal_kind": "user", "user_id": str(uuid.uuid4())}},
            }
        ),
    }
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        authorize_call(session, actor, "transfer_create", params)
        rejected(
            session,
            "SELECT lodge_library_transfer_create(:project,:id,CAST(:request AS jsonb))",
            params,
            "22023",
        )


def test_folder_copy_retains_inherited_floor_after_source_declassification_and_move(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    from datetime import timedelta

    f = access_fixture
    job_id, lease, grant_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    actor = AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )
    with tenant_scope(f.tenant), Session(owner_engine) as owner:
        owner.execute(
            text("UPDATE users SET tenant_id=:tenant WHERE id=CAST(:id AS uuid)"),
            {"tenant": f.tenant, "id": actor.user_id},
        )
        root = library.project_root(owner, f.project)
        ancestor = library.create_folder(owner, f.project, root, "Restricted source")
        library.set_folder_access(
            owner,
            f.project,
            ancestor,
            scopes=[{"dimension_id": str(f.dimension), "acceptable_keys": [str(f.first)]}],
            markings=[],
        )
        source = library.create_folder(owner, f.project, ancestor, "Inherited folder")
        target = library.create_folder(owner, f.project, root, "Independent copy")
        destination = library.create_folder(owner, f.project, root, "Other destination")
        with library_folder_scope(target), principal_scope(f.principal):
            document = Document(
                project_id=f.project,
                tenant_id=f.tenant,
                title="Copied payload",
                source_path="copy.txt",
            )
            owner.add(document)
            owner.flush()
            document_id = document.id
            owner.commit()
        replace_principal_grants(
            owner,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=grant_id,
            key_ids=[f.first],
        )
        owner.add(
            LibraryTransfer(
                id=job_id,
                project_id=f.project,
                tenant_id=f.tenant,
                principal_kind="user",
                principal_id=actor.user_id,
                request={"operation": "copy", "items": [{"type": "folder", "id": str(source)}]},
                state="running",
                plan_ready=True,
                lease_token=lease,
                lease_until=utcnow() + timedelta(minutes=5),
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        owner.flush()
        owner.add(
            LibraryTransferEntry(
                job_id=job_id,
                ordinal=0,
                source_type="folder",
                source_id=source,
                name="Inherited folder",
                relative_path="Inherited folder",
            )
        )
        owner.commit()
    try:
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            params = {
                "project": f.project,
                "job": job_id,
                "lease": lease,
                "source": json.dumps({"type": "folder", "id": str(source)}),
                "target": json.dumps({"type": "folder", "id": str(target)}),
            }
            authorize_call(session, actor, "transfer_record", params)
            session.execute(
                text(
                    "SELECT lodge_library_transfer_record(:project,:job,:lease,"
                    "CAST(:source AS jsonb),CAST(:target AS jsonb))"
                ),
                params,
            )
            session.commit()
            assert session.get(Document, document_id) is not None
            assert (
                session.execute(
                    text("SELECT name,evidence FROM library_transfer_entries WHERE job_id=:job"),
                    {"job": job_id},
                ).all()
                == []
            )
            from backend.modules.library.transfers.ledger import results

            page = results(session, f.project, job_id, actor, 0, 100)
            assert [item.id for item in page.items] == [target] and not page.has_more
        with tenant_scope(f.tenant), Session(owner_engine) as owner:
            library.set_folder_access(owner, f.project, ancestor, scopes=[], markings=[])
            library.move_items(owner, f.project, [library.ItemRef("folder", target)], destination)
            owner.commit()
            required = owner.execute(
                text(
                    "SELECT t.scope_requirements FROM documents d "
                    "JOIN access_tuples t ON t.id=d.access_tuple_id WHERE d.id=:id"
                ),
                {"id": document_id},
            ).scalar_one()
            assert required[0]["acceptable_keys"] == [str(f.first)]
            replace_principal_grants(
                owner, f.project, f.principal, source_kind="direct", source_id=grant_id, key_ids=[]
            )
            owner.commit()
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            assert session.get(Document, document_id) is None
    finally:
        with Session(owner_engine) as owner:
            owner.execute(text("DELETE FROM documents WHERE id=:id"), {"id": document_id})
            owner.execute(text("DELETE FROM asset_folders WHERE id=:id"), {"id": target})
            owner.commit()


def test_transfer_pages_hide_historical_names_and_require_exact_signed_reads(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    job_id = uuid.uuid4()
    actor = AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )
    identities = [uuid.uuid4() for _ in range(1005)]
    with Session(owner_engine) as owner:
        owner.execute(
            text("UPDATE users SET tenant_id=:tenant WHERE id=CAST(:id AS uuid)"),
            {"tenant": f.tenant, "id": actor.user_id},
        )
        owner.add(
            LibraryTransfer(
                id=job_id,
                project_id=f.project,
                tenant_id=f.tenant,
                principal_kind="user",
                principal_id=actor.user_id,
                state="succeeded",
                plan_ready=True,
                total=1005,
                completed=1005,
                results_count=1005,
                request={"operation": "copy", "items": []},
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        owner.flush()
        owner.add_all(
            [
                LibraryTransferEntry(
                    job_id=job_id,
                    ordinal=i,
                    source_type="file",
                    source_id=identity,
                    name="Private historical name",
                    relative_path="Private folder/name",
                    state="copied",
                    target={"type": "file", "id": str(identity), "name": "Never disclose"},
                    evidence={"tuple_ids": [], "private": "Never disclose"},
                )
                for i, identity in enumerate(identities)
            ]
        )
        owner.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert (
            session.execute(
                text("SELECT name FROM library_transfer_entries WHERE job_id=:id"), {"id": job_id}
            ).all()
            == []
        )
        params = {
            "project": f.project,
            "job": job_id,
            "mode": "results",
            "offset": 0,
            "limit": 1000,
        }
        statement = "SELECT lodge_library_transfer_entries(:project,:job,:mode,:offset,:limit)"
        rejected(session, statement, params)
        authorize_call(session, actor, "transfer_entries", params)
        rejected(session, statement, {**params, "mode": "evidence"})
        first = session.execute(text(statement), params).scalar_one()
        assert len(first) == 1000
        assert first[0]["target"] == {"type": "file", "id": str(identities[0])}
        assert "Private" not in json.dumps(first) and "Never disclose" not in json.dumps(first)
        from backend.modules.library.transfers.ledger import results

        last = results(session, f.project, job_id, actor, 1000, 100)
        assert [item.id for item in last.items] == identities[1000:] and not last.has_more
