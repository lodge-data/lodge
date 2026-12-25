from enum import StrEnum


class InputRequestReadRequestedVia(StrEnum):
    API_KEY = "api_key"
    IN_APP_AGENT = "in_app_agent"
    MCP = "mcp"
    SESSION = "session"

    def __str__(self) -> str:
        return str(self.value)
