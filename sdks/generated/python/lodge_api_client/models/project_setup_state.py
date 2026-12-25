from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.project_setup_state_agent_choice_type_0 import ProjectSetupStateAgentChoiceType0
from ..models.project_setup_state_agent_connections_item import ProjectSetupStateAgentConnectionsItem

if TYPE_CHECKING:
    from ..models.setup_step import SetupStep


T = TypeVar("T", bound="ProjectSetupState")


@_attrs_define
class ProjectSetupState:
    """
    Attributes:
        agent_choice (None | ProjectSetupStateAgentChoiceType0): The project's recorded preference for which AI works on
            the goal. It does not complete the agent step for anyone.
        agent_connections (list[ProjectSetupStateAgentConnectionsItem]): Every kind of AI the caller has connected to
            this project: chat_assistant for a live Lodge MCP sign-in (Claude.ai, ChatGPT or another MCP client),
            coding_agent for an active API key the caller created for this project, built_in for a conversation the caller
            started with Lodge's built-in agent. The agent step is done when this is not empty.
        complete (bool):
        data_map_ready (bool): True once the project's Data Map has at least one kind of item, which happens after data
            is added and organized. It is not a step.
        engagement_id (None | UUID):
        goal (None | str):
        pending_input_requests (int):
        plan_tier (str):
        project_id (UUID):
        seats_limit (int | None):
        seats_used (int):
        signup_goal (None | str):
        steps (list[SetupStep]):
        unapproved_access_changes (int): Access changes nobody approved: people can now open records nobody accepted
            them opening, found by the project's persona checks. Counted only for a caller who can review and accept them
            (access.check and access.rules.write); 0 otherwise.
    """

    agent_choice: None | ProjectSetupStateAgentChoiceType0
    agent_connections: list[ProjectSetupStateAgentConnectionsItem]
    complete: bool
    data_map_ready: bool
    engagement_id: None | UUID
    goal: None | str
    pending_input_requests: int
    plan_tier: str
    project_id: UUID
    seats_limit: int | None
    seats_used: int
    signup_goal: None | str
    steps: list[SetupStep]
    unapproved_access_changes: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        agent_choice: None | str
        if isinstance(self.agent_choice, ProjectSetupStateAgentChoiceType0):
            agent_choice = self.agent_choice.value
        else:
            agent_choice = self.agent_choice

        agent_connections = []
        for agent_connections_item_data in self.agent_connections:
            agent_connections_item = agent_connections_item_data.value
            agent_connections.append(agent_connections_item)

        complete = self.complete

        data_map_ready = self.data_map_ready

        engagement_id: None | str
        if isinstance(self.engagement_id, UUID):
            engagement_id = str(self.engagement_id)
        else:
            engagement_id = self.engagement_id

        goal: None | str
        goal = self.goal

        pending_input_requests = self.pending_input_requests

        plan_tier = self.plan_tier

        project_id = str(self.project_id)

        seats_limit: int | None
        seats_limit = self.seats_limit

        seats_used = self.seats_used

        signup_goal: None | str
        signup_goal = self.signup_goal

        steps = []
        for steps_item_data in self.steps:
            steps_item = steps_item_data.to_dict()
            steps.append(steps_item)

        unapproved_access_changes = self.unapproved_access_changes

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "agent_choice": agent_choice,
                "agent_connections": agent_connections,
                "complete": complete,
                "data_map_ready": data_map_ready,
                "engagement_id": engagement_id,
                "goal": goal,
                "pending_input_requests": pending_input_requests,
                "plan_tier": plan_tier,
                "project_id": project_id,
                "seats_limit": seats_limit,
                "seats_used": seats_used,
                "signup_goal": signup_goal,
                "steps": steps,
                "unapproved_access_changes": unapproved_access_changes,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.setup_step import SetupStep  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_agent_choice(data: object) -> None | ProjectSetupStateAgentChoiceType0:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                agent_choice_type_0 = ProjectSetupStateAgentChoiceType0(data)

                return agent_choice_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ProjectSetupStateAgentChoiceType0, data)

        agent_choice = _parse_agent_choice(d.pop("agent_choice"))

        agent_connections = []
        _agent_connections = d.pop("agent_connections")
        for agent_connections_item_data in _agent_connections:
            agent_connections_item = ProjectSetupStateAgentConnectionsItem(agent_connections_item_data)

            agent_connections.append(agent_connections_item)

        complete = d.pop("complete")

        data_map_ready = d.pop("data_map_ready")

        def _parse_engagement_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                engagement_id_type_0 = UUID(data)

                return engagement_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        engagement_id = _parse_engagement_id(d.pop("engagement_id"))

        def _parse_goal(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        goal = _parse_goal(d.pop("goal"))

        pending_input_requests = d.pop("pending_input_requests")

        plan_tier = d.pop("plan_tier")

        project_id = UUID(d.pop("project_id"))

        def _parse_seats_limit(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        seats_limit = _parse_seats_limit(d.pop("seats_limit"))

        seats_used = d.pop("seats_used")

        def _parse_signup_goal(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        signup_goal = _parse_signup_goal(d.pop("signup_goal"))

        steps = []
        _steps = d.pop("steps")
        for steps_item_data in _steps:
            steps_item = SetupStep.from_dict(steps_item_data)

            steps.append(steps_item)

        unapproved_access_changes = d.pop("unapproved_access_changes")

        project_setup_state = cls(
            agent_choice=agent_choice,
            agent_connections=agent_connections,
            complete=complete,
            data_map_ready=data_map_ready,
            engagement_id=engagement_id,
            goal=goal,
            pending_input_requests=pending_input_requests,
            plan_tier=plan_tier,
            project_id=project_id,
            seats_limit=seats_limit,
            seats_used=seats_used,
            signup_goal=signup_goal,
            steps=steps,
            unapproved_access_changes=unapproved_access_changes,
        )

        project_setup_state.additional_properties = d
        return project_setup_state

    @property
    def additional_keys(self) -> list[str]:
        return list(self.additional_properties.keys())

    def __getitem__(self, key: str) -> Any:
        return self.additional_properties[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.additional_properties[key] = value

    def __delitem__(self, key: str) -> None:
        del self.additional_properties[key]

    def __contains__(self, key: str) -> bool:
        return key in self.additional_properties
