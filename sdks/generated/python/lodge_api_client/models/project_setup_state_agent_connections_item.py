from enum import StrEnum


class ProjectSetupStateAgentConnectionsItem(StrEnum):
    BUILT_IN = "built_in"
    CHAT_ASSISTANT = "chat_assistant"
    CODING_AGENT = "coding_agent"

    def __str__(self) -> str:
        return str(self.value)
