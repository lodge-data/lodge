"""What a template copy refuses to carry: connectors, secrets and outside ids.

A copy never brings a connector, its credentials or a tenant secret, and a
template that names anything outside itself (another project's table, a
connector, a Library folder) is refused before anything is written.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.settings.tenant_store import set_tenant_override
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineNodeSpec,
)
from backend.models.pipelines.definitions import ManagedPipelineNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tenants.tenant_config_overrides import TenantConfigOverride
from backend.modules.managed_pipelines.definitions.service import create_pipeline_definition
from backend.modules.managed_pipelines.nodes.types import STEP_OUTPUT_FOLDER_KEY
from backend.modules.projects.definition_copy import (
    DefinitionCopyError,
    copy_markers,
)
from backend.tests.support.definition_copy_readback import (
    copied_definition_content,
    copy_into,
    definition_counts,
    project_rows,
)
from backend.tests.support.definition_copy_world import (
    EXPECTED_CREATED,
    SCORING_PIPELINE,
    SUPPLIER_ROWS,
    Org,
    TemplateWorld,
    _table,
    build_template,
    make_org,
)
from backend.tests.support.self_serve_signup import (
    configure_self_serve_signup,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _storage_metering_inside_the_test_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    # Storage metering opens its own connection, which cannot see a tenant
    # created inside this savepoint-isolated test; the signup tests' setup
    # routes it around that.
    configure_self_serve_signup(monkeypatch)


@pytest.fixture
def template(db_session: Session) -> TemplateWorld:
    world = build_template(db_session, make_org(db_session, "Template"))
    db_session.commit()
    return world


@pytest.fixture
def target(db_session: Session) -> Org:
    org = make_org(db_session, "Customer")
    db_session.commit()
    return org


# ---------------------------------------------------------------------------
# 2. Connectors, credentials and tenant secrets are never copied
# ---------------------------------------------------------------------------


def _template_connector(session: Session, org: Org) -> ConnectorConfig:
    with tenant_scope(org.tenant_id):
        connector = ConnectorConfig(
            tenant_id=org.tenant_id,
            project_id=org.project.id,
            connector_type="google_drive",
            display_name="Template Drive",
            credentials_encrypted=encrypt_credentials({"refresh_token": "template-secret"}),
            status="active",
            config_json={},
        )
        session.add(connector)
        session.flush()
    return connector


def _target_secrets(session: Session, target: Org) -> tuple[list, list]:
    with tenant_scope(target.tenant_id):
        connectors = project_rows(session, ConnectorConfig, target.project.id)
        overrides = list(
            session.exec(
                select(TenantConfigOverride).where(
                    TenantConfigOverride.tenant_id == target.tenant_id
                )
            ).all()
        )
    return connectors, overrides


def test_an_unreferenced_connector_and_tenant_secrets_stay_behind(
    db_session: Session, template: TemplateWorld, target: Org
) -> None:
    _template_connector(db_session, template.org)
    with tenant_scope(template.org.tenant_id):
        set_tenant_override(
            db_session, template.org.tenant_id, "provider_openai_api_key", "sk-template-secret"
        )
        set_tenant_override(db_session, template.org.tenant_id, "agent_model", "openai:gpt-4.1")
    db_session.commit()

    report = copy_into(db_session, template, target)
    db_session.commit()

    assert report.created == EXPECTED_CREATED
    connectors, overrides = _target_secrets(db_session, target)
    assert connectors == []
    assert overrides == []
    content = copied_definition_content(db_session, target.project)
    assert "template-secret" not in repr(content)
    assert "sk-template-secret" not in repr(content)


def test_a_pipeline_step_that_syncs_a_connector_refuses_the_copy(
    db_session: Session, template: TemplateWorld, target: Org
) -> None:
    connector = _template_connector(db_session, template.org)
    with tenant_scope(template.org.tenant_id), selected_branch_scope(None):
        create_pipeline_definition(
            db_session,
            project=template.org.project,
            actor_id=template.org.user.id,
            body=ManagedPipelineDefinitionCreate(
                project_id=template.org.project.id,
                name="Drive sync",
                nodes=[
                    ManagedPipelineNodeSpec(
                        node_key="sync",
                        node_type="connector_sync",
                        config={"connector_id": str(connector.id), "dispatch_mode": "pipeline"},
                    )
                ],
            ),
        )
    db_session.commit()

    with pytest.raises(DefinitionCopyError) as refused:
        copy_into(db_session, template, target)

    message = str(refused.value)
    assert "Drive sync" in message
    assert f"a connector ({connector.id})" in message
    db_session.rollback()
    assert not any(definition_counts(db_session, target.project).values())
    assert _target_secrets(db_session, target) == ([], [])


def test_a_table_filled_by_a_connector_refuses_the_copy(
    db_session: Session, template: TemplateWorld, target: Org
) -> None:
    connector = _template_connector(db_session, template.org)
    with tenant_scope(template.org.tenant_id):
        table = db_session.get(DataTable, template.suppliers.id)
        table.connector_config_id = connector.id
        db_session.add(table)
    db_session.commit()

    with pytest.raises(DefinitionCopyError, match="'Suppliers' is filled by a connector"):
        copy_into(db_session, template, target)

    db_session.rollback()
    assert not any(definition_counts(db_session, target.project).values())
    assert _target_secrets(db_session, target) == ([], [])


# ---------------------------------------------------------------------------
# 3. An id from another project refuses the copy before anything is written
# ---------------------------------------------------------------------------


def test_a_step_naming_another_projects_table_refuses_and_writes_nothing(
    db_session: Session, target: Org
) -> None:
    org = make_org(db_session, "Template")
    with tenant_scope(org.tenant_id), selected_branch_scope(None):
        elsewhere = Project(
            name="Elsewhere", owner_id=org.user.id, tenant_id=org.tenant_id, description=""
        )
        db_session.add(elsewhere)
        db_session.flush()
        foreign_table = _table(db_session, elsewhere, "Foreign", SUPPLIER_ROWS)
    world = build_template(
        db_session, org, extra_settings={"lookup_table_id": str(foreign_table.id)}
    )
    db_session.commit()

    with pytest.raises(DefinitionCopyError) as refused:
        copy_into(db_session, world, target)

    message = str(refused.value)
    assert "not part of its definition" in message
    assert f"pipeline '{SCORING_PIPELINE}' refers to" in message
    assert str(foreign_table.id) in message
    db_session.rollback()
    assert not any(definition_counts(db_session, target.project).values())
    with tenant_scope(target.tenant_id):
        assert copy_markers(db_session, target.project.id) == []


# ---------------------------------------------------------------------------
# 4. Library folders are never copied
# ---------------------------------------------------------------------------


def test_a_step_writing_into_a_library_folder_refuses_the_copy(
    db_session: Session, template: TemplateWorld, target: Org
) -> None:
    with tenant_scope(template.org.tenant_id), selected_branch_scope(None):
        refresh = db_session.exec(
            select(ManagedPipelineNode).where(ManagedPipelineNode.node_key == "refresh")
        ).one()
        refresh.config = {**refresh.config, STEP_OUTPUT_FOLDER_KEY: str(uuid.uuid4())}
        db_session.add(refresh)
        db_session.flush()
    db_session.commit()

    with pytest.raises(DefinitionCopyError) as refused:
        copy_into(db_session, template, target)

    message = str(refused.value)
    assert f"of pipeline '{SCORING_PIPELINE}' writes into a Library folder" in message
    db_session.rollback()
    assert not any(definition_counts(db_session, target.project).values())
