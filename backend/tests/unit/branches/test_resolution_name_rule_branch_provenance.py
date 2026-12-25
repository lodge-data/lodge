"""The two things that made name rules unusable in the real agent workflow.

Both were reachable only through the path the product agent actually takes,
which is why the existing suite missed them: it called the store directly, on
Main, with no branch and no agent loop.

1. The agent branches before it mutates. Superseding the active contract meant
   assigning ``enabled`` on a row owned by Main, which the branch write guard
   refuses -- so every apply from inside a branch died.
2. ``apply_resolution_name_rules`` is an ``ontology_write``. The loop rejects a
   successful write that carries no provenance marker, and the tool recorded
   none and exposed no way for the agent to cite what it read.

So these tests drive the store inside ``selected_branch_scope`` and the tool
through ``_execute_sync`` with a real invocation context, and assert on the
lineage rows and the marker rather than on the return payload alone.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.provenance import provenance_emitted
from backend.core.agent.resolution_name_rule_tools import ApplyResolutionNameRulesTool
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_NAME_RULE_SAME_ENTITY,
    EntityResolutionContract,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.modules.ontology.identity_resolution.name_rules import (
    active_contract,
    apply_name_rules,
    stored_name_rules,
)

pytestmark = pytest.mark.unit

ETYPE = "organization"


def _contract(db_session: Session, project: Project) -> EntityResolutionContract:
    """A Main contract carrying policy a successor version must not lose."""

    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ETYPE,
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        review_mode="llm",
        auto_apply_confidence=0.75,
        qa_sample_size=42,
        cluster_validation_policy={"enabled": True},
        metadata_json={"resolution_profile": "hybrid_semantic"},
    )
    db_session.add(contract)
    db_session.commit()
    db_session.refresh(contract)
    return contract


def _branch(db_session: Session, project: Project, name: str) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)
    return branch


def _workspace(db_session: Session, project: Project) -> OntologyWorkspace:
    workspace = OntologyWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Ontology",
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    return workspace


def _entity(db_session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=ETYPE,
        canonical_name=name,
        context_summary=f"{name} appears in cable traffic",
    )
    db_session.add(entity)
    db_session.commit()
    db_session.refresh(entity)
    return entity


def _conversation(db_session: Session, project: Project, admin_user: User) -> Conversation:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="resolution prep",
    )
    db_session.add(conversation)
    db_session.commit()
    db_session.refresh(conversation)
    return conversation


def _contracts_on_main(db_session: Session, project: Project) -> list[EntityResolutionContract]:
    return list(
        db_session.exec(
            select(EntityResolutionContract)
            .where(col(EntityResolutionContract.project_id) == project.id)
            .where(col(EntityResolutionContract.project_branch_id).is_(None))
            .order_by(col(EntityResolutionContract.version))
            .execution_options(include_all_project_branches=True)
        ).all()
    )


def _auth(user: User) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
        tenant_id=user.tenant_id,
    )


def _rule_change(name: str = "CIA") -> dict:
    return {
        "name": name,
        "decision": RESOLUTION_NAME_RULE_SAME_ENTITY,
        "note": "one agency across the corpus",
    }


class TestBranchScope:
    """Defect 1: superseding a Main-owned contract from inside a branch."""

    def test_apply_in_a_branch_leaves_mains_contract_alone(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """The live failure: ``EntityResolutionContract.enabled was assigned on
        a row owned by Main``. The branch must mint its own successor instead."""

        main_contract = _contract(db_session, project)
        branch = _branch(db_session, project, "name-rules")

        with selected_branch_scope(branch.id):
            successor, applied = apply_name_rules(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name=ETYPE,
                changes=[_rule_change()],
            )
            db_session.commit()

            assert successor.project_branch_id == branch.id
            assert successor.enabled is True
            assert successor.version == 2
            assert [entry["normalized_name"] for entry in applied] == ["cia"]
            # The branch reads its own rules back, not Main's empty set.
            visible = active_contract(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name=ETYPE,
            )
            assert visible is not None
            assert visible.id == successor.id
            assert [entry["normalized_name"] for entry in stored_name_rules(visible)] == ["cia"]

        main_rows = _contracts_on_main(db_session, project)
        assert [(row.version, row.enabled) for row in main_rows] == [(1, True)]
        assert stored_name_rules(main_rows[0]) == []
        assert main_rows[0].id == main_contract.id
        # Main still resolves to its own untouched contract.
        on_main = active_contract(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=ETYPE,
        )
        assert on_main is not None and on_main.id == main_contract.id

    def test_successor_carries_the_policy_of_the_version_it_replaces(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """A name rule must not quietly reset the rest of the contract.

        The successor was hand-built from a subset of columns, so approving a
        name dropped ``review_mode``, ``auto_apply_confidence``, the QA sample
        size, and the cluster validation policy back to their defaults -- a
        policy change nobody asked for, on a row a run pins by version.
        """

        _contract(db_session, project)
        successor, _applied = apply_name_rules(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=ETYPE,
            changes=[_rule_change()],
        )
        db_session.commit()

        assert successor.review_mode == "llm"
        assert successor.auto_apply_confidence == pytest.approx(0.75)
        assert successor.qa_sample_size == 42
        assert successor.cluster_validation_policy == {"enabled": True}
        assert successor.metadata_json == {"resolution_profile": "hybrid_semantic"}

    def test_second_batch_supersedes_only_the_branch_lineage(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Two reviews in one branch leave one enabled branch contract."""

        _contract(db_session, project)
        branch = _branch(db_session, project, "name-rules-twice")

        with selected_branch_scope(branch.id):
            first, _ = apply_name_rules(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name=ETYPE,
                changes=[_rule_change("CIA")],
            )
            db_session.commit()
            second, applied = apply_name_rules(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name=ETYPE,
                changes=[_rule_change("KUBARK")],
            )
            db_session.commit()

            assert first.enabled is False
            assert second.enabled is True
            assert (first.version, second.version) == (2, 3)
            # The second batch builds on the first: both rules survive.
            assert sorted(entry["normalized_name"] for entry in applied) == ["cia", "kubark"]

        assert [(row.version, row.enabled) for row in _contracts_on_main(db_session, project)] == [
            (1, True)
        ]

    def test_main_still_supersedes_its_own_contract(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """The branch fix must not stop Main from versioning normally."""

        main_contract = _contract(db_session, project)
        successor, _applied = apply_name_rules(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=ETYPE,
            changes=[_rule_change()],
        )
        db_session.commit()

        assert main_contract.enabled is False
        assert successor.enabled is True
        assert successor.project_branch_id is None
        assert [(row.version, row.enabled) for row in _contracts_on_main(db_session, project)] == [
            (1, False),
            (2, True),
        ]


class TestToolProvenance:
    """Defect 2: an ontology_write that recorded no lineage at all."""

    def _tool(self, session_factory, project: Project, admin_user: User, conversation):
        tool = ApplyResolutionNameRulesTool(
            session_factory,
            project.id,
            user_id=admin_user.id,
            auth_user=_auth(admin_user),
        )
        tool.set_invocation_context(
            AgentInvocationContext(
                conversation_id=conversation.id,
                model_id="test-model",
                tool_name=tool.name(),
                tool_call_id="call-1",
                turn_index=0,
                user_id=admin_user.id,
            )
        )
        return tool

    def _edges(self, db_session: Session, workspace_id: uuid.UUID) -> list[AssetEdge]:
        return list(
            db_session.exec(
                select(AssetEdge)
                .where(AssetEdge.downstream_kind == "ontology_workspace")
                .where(AssetEdge.downstream_id == workspace_id)
                .execution_options(include_all_project_branches=True)
            ).all()
        )

    def test_apply_records_citation_and_action_lineage(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        session_factory,
    ) -> None:
        """The regression: this returned a bare payload and the loop rejected
        the write as unprovenanced after the contract version was already
        committed."""

        _contract(db_session, project)
        workspace = _workspace(db_session, project)
        entity = _entity(db_session, project, "CIA")
        conversation = _conversation(db_session, project, admin_user)
        tool = self._tool(session_factory, project, admin_user, conversation)

        result = tool._execute_sync(
            {
                "entity_type_name": ETYPE,
                "rules": [_rule_change()],
                "source_refs": [{"kind": "entity", "id": str(entity.id)}],
            }
        )

        assert "error" not in result, result
        assert result["applied_count"] == 1
        assert provenance_emitted(result) is True
        # One citation edge for the cited entity, one agent-action edge.
        assert result["_provenance"]["records"] == 2

        by_type = {edge.edge_type: edge for edge in self._edges(db_session, workspace.id)}
        assert set(by_type) == {"evidence_for", "agent_action"}
        assert by_type["evidence_for"].upstream_id == entity.id
        assert by_type["agent_action"].upstream_id == conversation.id
        locator = {"surface": "vocabulary", "entity_type": ETYPE}
        assert by_type["agent_action"].downstream_locator == locator
        assert by_type["agent_action"].edge_metadata["ai_provenance"]["action"] == (
            "apply_resolution_name_rules"
        )

    def test_apply_without_evidence_writes_nothing(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        session_factory,
    ) -> None:
        """No evidence, no rule. The old tool had no evidence parameter at all,
        so the loop's rejection message asked for something the agent could not
        send."""

        _contract(db_session, project)
        _workspace(db_session, project)
        conversation = _conversation(db_session, project, admin_user)
        tool = self._tool(session_factory, project, admin_user, conversation)

        result = tool._execute_sync({"entity_type_name": ETYPE, "rules": [_rule_change()]})

        assert "source_refs" in result["error"]
        assert result["applied_count"] == 0
        assert [row.version for row in _contracts_on_main(db_session, project)] == [1]

    def test_apply_with_fabricated_evidence_writes_nothing(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        session_factory,
    ) -> None:
        """A well-formed ref to an asset that does not exist is not evidence."""

        _contract(db_session, project)
        workspace = _workspace(db_session, project)
        conversation = _conversation(db_session, project, admin_user)
        tool = self._tool(session_factory, project, admin_user, conversation)

        result = tool._execute_sync(
            {
                "entity_type_name": ETYPE,
                "rules": [_rule_change()],
                "source_refs": [{"kind": "entity", "id": str(uuid.uuid4())}],
            }
        )

        assert "could not resolve" in result["error"]
        assert result["applied_count"] == 0
        assert [row.version for row in _contracts_on_main(db_session, project)] == [1]
        assert self._edges(db_session, workspace.id) == []

    def test_apply_from_inside_a_branch_succeeds_end_to_end(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        session_factory,
    ) -> None:
        """Both defects at once, in the order the live run hit them: branch
        first, then the provenance gate."""

        _contract(db_session, project)
        workspace = _workspace(db_session, project)
        entity = _entity(db_session, project, "CIA")
        conversation = _conversation(db_session, project, admin_user)
        tool = self._tool(session_factory, project, admin_user, conversation)
        branch = _branch(db_session, project, "agent-name-rules")

        with selected_branch_scope(branch.id):
            result = tool._execute_sync(
                {
                    "entity_type_name": ETYPE,
                    "rules": [_rule_change()],
                    "source_refs": [{"kind": "entity", "id": str(entity.id)}],
                }
            )

            assert "error" not in result, result
            assert provenance_emitted(result) is True
            assert result["contract_version"] == 2
            visible = active_contract(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name=ETYPE,
            )
            assert visible is not None
            assert visible.project_branch_id == branch.id

        assert [(row.version, row.enabled) for row in _contracts_on_main(db_session, project)] == [
            (1, True)
        ]
        assert {edge.edge_type for edge in self._edges(db_session, workspace.id)} == {
            "evidence_for",
            "agent_action",
        }
