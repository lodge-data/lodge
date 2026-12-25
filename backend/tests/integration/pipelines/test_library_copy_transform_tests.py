"""Independent transforms retain authored fixture contracts, with fresh test identities."""

import uuid

from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.core.middleware.library_context import library_folder_scope
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.transforms import Transform
from backend.models.transforms.tests import TransformTest
from backend.modules.assets import AssetKind
from backend.modules.library import operations
from backend.modules.library.transfers.copy_configuration import clone_configuration
from backend.tests.support.data_access import access_fixture as access_fixture


def test_transform_copy_keeps_complete_authored_test_fixtures_with_independent_rows(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    actor = uuid.UUID(f.principal.principal_id)
    user = AuthUser(
        user_id=str(actor), email="reader@example.test", display_name="Reader", tenant_id=f.tenant
    )
    fixture = {"source": [{"value": "Complete fixture 文" * 5000}, {"value": None}]}
    expected = [{"complete": "Expected full output" * 5000}]
    with tenant_scope(f.tenant), Session(owner_engine) as owner:
        root = operations.project_root(owner, f.project)
        source = Transform(
            project_id=f.project,
            tenant_id=f.tenant,
            display_name="Reusable transform",
            kind="python",
            source_code="result = source",
            created_by=actor,
        )
        owner.add(source)
        owner.flush()
        test = TransformTest(
            transform_id=source.id,
            tenant_id=f.tenant,
            name="Full fixture",
            description="Contract",
            fixture_inputs=fixture,
            expected_output=expected,
            last_outcome="pass",
            last_error="Old execution error",
            last_actual_output=[{"old": True}],
            created_by=actor,
        )
        owner.add(test)
        owner.commit()
        source_id, test_id = source.id, test.id
    with tenant_scope(f.tenant), principal_scope(f.principal), library_folder_scope(root):
        with Session(engine) as session:
            target, _ = clone_configuration(
                session, f.project, source_id, AssetKind.TRANSFORM, user, uuid.uuid4(), lambda: None
            )
            copied = session.exec(
                select(TransformTest).where(TransformTest.transform_id == target.id)
            ).one()
            assert target.id != source_id and copied.id != test_id
            assert copied.name == "Full fixture" and copied.fixture_inputs == fixture
            assert copied.expected_output == expected and copied.description == "Contract"
            assert copied.last_outcome is copied.last_error is copied.last_actual_output is None
            copied.fixture_inputs["source"][0]["value"] = "Independent edit"
            assert session.get(TransformTest, test_id).fixture_inputs == fixture
            session.rollback()
