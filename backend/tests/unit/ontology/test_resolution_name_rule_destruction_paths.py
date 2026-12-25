"""Every remaining path that used to destroy approved name rules.

A name rule is curated judgement: somebody read the corpus and decided that a
canonical name denotes one entity. They are expensive to produce and their loss
is silent -- the report just says ``rules=0`` again and the adjudicator gets the
whole quadratic workload back.

The hand-listed-column bug in ``create_resolution_contract`` and the admin PATCH
route is covered by ``test_resolution_contract_name_rule_carry_forward`` and
``backend/tests/api/test_resolution_contract_supersede_paths``. Three paths
survived it, each of which builds a contract without going through a supersede:

1. ``ensure_resolution_contract`` -- the default-contract bootstrap, which runs
   at the START OF EVERY RESOLUTION RUN via ``validated_resolution_contract``.
   One drifted namespace refreshed the default and rebuilt the row from
   scratch.
2. the tabular source-defined contract sync, which re-runs on every
   materialization and rebuilt the row from the compiled mapping.
3. project branch merge, which promoted no contract at all: the branch's
   contract was purged and Main's older version came back into force. The
   merge itself is driven end to end in
   ``backend/tests/integration/test_project_branch_resolution_contract_merge``;
   what is pinned here is that inheritance works in the other direction and
   that promotion stays quiet when nothing changed.

The agent tool is exercised here rather than the service function, because the
agent tool is the path that actually lost the rules in production.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.ontology_workspace import OntologyWorkspaceControlTool
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.modules.ontology.identity_resolution.contract_admin import (
    create_resolution_contract,
)
from backend.modules.ontology.identity_resolution.contracts_defaults import (
    ensure_resolution_contract,
)
from backend.modules.ontology.identity_resolution.name_rules import apply_name_rules
from backend.modules.ontology.identity_resolution.source_contracts.source_contract_store import (
    ensure_source_defined_resolution_contract_for_mapping,
)
from backend.modules.project_branches.merge_resolution_contracts import (
    branch_resolution_contracts,
)
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping

pytestmark = pytest.mark.unit

ENTITY_TYPE = "organization"


# ----------------------------------------------------------------------
# Helpers


def _stored_rules(
    session: Session,
    project_id: uuid.UUID,
    *,
    entity_type_name: str = ENTITY_TYPE,
) -> set[str]:
    """The active contract's rule names, read straight from the table.

    Deliberately not routed through ``stored_name_rules``: a test that observes
    a fix through the helper the fix uses can only fail to import on the broken
    tree, not fail.
    """

    contract = session.exec(
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project_id)
        .where(col(EntityResolutionContract.entity_type_name) == entity_type_name)
        .where(col(EntityResolutionContract.enabled).is_(True))
        .order_by(col(EntityResolutionContract.version).desc())
    ).first()
    return {
        str(rule.get("normalized_name"))
        for rule in (contract.name_rules if contract else None) or []
        if isinstance(rule, dict)
    }


def _approve(
    session: Session,
    project_id: uuid.UUID,
    *,
    entity_type_name: str = ENTITY_TYPE,
    tenant_id: uuid.UUID | None = None,
) -> None:
    apply_name_rules(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
        changes=[
            {
                "name": "CIA",
                "decision": "same_entity",
                "note": "one agency in this corpus",
                "aliases": ["Central Intelligence Agency"],
            },
            {"name": "Headquarters", "decision": "adjudicate"},
        ],
        approved_via="agent",
    )
    session.commit()


# ----------------------------------------------------------------------
# The agent tool, which is the path that lost them in production


@pytest.fixture
def control_tool(
    session_factory: Any,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> OntologyWorkspaceControlTool:
    monkeypatch.setenv("LODGE_ENTITY_ENCODER_MODEL", "encoder-test")
    monkeypatch.setenv("LODGE_ENTITY_ENCODER_MODEL_VERSION", "encoder-test-v1")
    workspace = OntologyWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Ontology Studio",
        created_by=admin_user.id,
    )
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Name rule survival",
    )
    db_session.add_all(
        [
            workspace,
            conversation,
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=ENTITY_TYPE,
                display_name="Organization",
                properties=[{"name": "address", "type": "text"}],
            ),
        ]
    )
    db_session.commit()
    db_session.refresh(workspace)
    db_session.refresh(conversation)
    tool = OntologyWorkspaceControlTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(workspace.id),
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="call-test",
            turn_index=0,
            user_id=admin_user.id,
        )
    )
    return tool


def _configure(tool: OntologyWorkspaceControlTool, **extra: Any) -> Any:
    result = asyncio.run(
        tool.execute(
            {
                "action": "configure_resolution",
                "entity_type_name": ENTITY_TYPE,
                "strategy": "probabilistic_auto",
                "review_mode": "llm",
                **extra,
            }
        )
    )
    assert "error" not in result, result
    return result


def test_the_agent_tool_keeps_rules_it_was_never_given(
    control_tool: OntologyWorkspaceControlTool,
    db_session: Session,
    project: Project,
) -> None:
    """The live failure, driven through ``configure_resolution`` itself."""

    _configure(control_tool)
    _approve(db_session, project.id, tenant_id=project.tenant_id)
    assert _stored_rules(db_session, project.id) == {"cia", "headquarters"}

    _configure(control_tool, review_mode="manual")

    db_session.expire_all()
    assert _stored_rules(db_session, project.id) == {"cia", "headquarters"}


def test_the_agent_can_still_retract_a_rule(
    control_tool: OntologyWorkspaceControlTool,
    db_session: Session,
    project: Project,
) -> None:
    """Carry-forward must never resurrect a rule somebody deliberately cleared.

    The agent retracts through the name-rule lane -- a ``decision: None``
    change -- and a later reconfigure must not bring the retracted rule back.
    """

    _configure(control_tool)
    _approve(db_session, project.id, tenant_id=project.tenant_id)

    apply_name_rules(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ENTITY_TYPE,
        changes=[{"name": "Headquarters", "decision": None}],
        approved_via="agent",
    )
    db_session.commit()
    assert _stored_rules(db_session, project.id) == {"cia"}

    _configure(control_tool, review_mode="manual")

    db_session.expire_all()
    assert _stored_rules(db_session, project.id) == {"cia"}


# ----------------------------------------------------------------------
# 1. The default-contract bootstrap, which every run passes through


def test_the_default_contract_refresh_keeps_approved_rules(
    db_session: Session,
    project: Project,
) -> None:
    """``ensure_resolution_contract`` runs at the start of every run.

    A default contract whose namespaces drift is refreshed, and the refresh
    used to build the successor row by hand -- so the rules died before the
    run had generated a single candidate.
    """

    create_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ENTITY_TYPE,
        strategy="disabled",
        metadata_json={"default_contract": True},
    )
    db_session.commit()
    _approve(db_session, project.id, tenant_id=project.tenant_id)
    assert _stored_rules(db_session, project.id) == {"cia", "headquarters"}

    refreshed = ensure_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ENTITY_TYPE,
    )
    db_session.commit()

    assert refreshed.version > 1, "the refresh did not actually supersede anything"
    assert _stored_rules(db_session, project.id) == {"cia", "headquarters"}


def test_the_default_contract_bootstrap_invents_no_rules(
    db_session: Session,
    project: Project,
) -> None:
    """Carry-forward must not conjure rules onto a type that has none."""

    contract = ensure_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ENTITY_TYPE,
    )
    db_session.commit()

    assert contract.name_rules == []


# ----------------------------------------------------------------------
# 2. The tabular source-defined contract sync, which re-runs on materialize


def test_the_source_defined_contract_sync_keeps_approved_rules(
    db_session: Session,
    project: Project,
) -> None:
    """Re-materializing a tabular mapping must not wipe a name review."""

    _table, mapping = source_mapping(
        db_session,
        project,
        entity_type=ENTITY_TYPE,
        identity_columns=["org_id"],
        identity_resolution={
            "identifier_claims": [
                {"namespace": "duns", "column": "org_id", "role": "entity_unique"}
            ]
        },
    )
    first = ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    assert first is not None
    db_session.commit()
    _approve(db_session, project.id, tenant_id=project.tenant_id)
    assert _stored_rules(db_session, project.id) == {"cia", "headquarters"}

    # A schema change recompiles the contract, so the sync supersedes rather
    # than short-circuiting on an unchanged definition.
    mapping.mapping_config = {
        **dict(mapping.mapping_config or {}),
        "identity_resolution": {
            "identifier_claims": [
                {"namespace": "duns", "column": "org_id", "role": "entity_unique"}
            ],
            "composite_from_identity_columns": True,
        },
    }
    db_session.add(mapping)
    db_session.commit()
    resynced = ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    assert resynced is not None
    assert resynced.version > first.version, "the sync did not supersede anything"
    assert _stored_rules(db_session, project.id) == {"cia", "headquarters"}


# ----------------------------------------------------------------------
# 3. Project branch merge


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="name-rule-review",
        clock_at=datetime.now(timezone.utc),
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def test_a_branch_sees_the_rules_approved_on_main(
    db_session: Session,
    project: Project,
) -> None:
    """A fresh branch inherits Main's contract, rules included."""

    create_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ENTITY_TYPE,
        strategy="disabled",
    )
    db_session.commit()
    _approve(db_session, project.id, tenant_id=project.tenant_id)
    branch = _branch(db_session, project)

    with selected_branch_scope(branch.id):
        assert _stored_rules(db_session, project.id) == {"cia", "headquarters"}


def test_promoting_an_unchanged_branch_contract_mints_nothing(
    db_session: Session,
    project: Project,
) -> None:
    """Merge noise is its own failure: an identical policy is not a change."""

    create_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ENTITY_TYPE,
        strategy="disabled",
    )
    db_session.commit()
    _approve(db_session, project.id, tenant_id=project.tenant_id)
    branch = _branch(db_session, project)

    with selected_branch_scope(branch.id):
        # A no-op apply returns the inherited contract without minting a
        # branch-owned version, so the branch owns nothing to promote.
        apply_name_rules(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=ENTITY_TYPE,
            changes=[{"name": "Nowhere", "decision": None}],
            approved_via="agent",
        )
        db_session.commit()

    assert branch_resolution_contracts(db_session, branch=branch, actor_id=None) == []
    assert _stored_rules(db_session, project.id) == {"cia", "headquarters"}
