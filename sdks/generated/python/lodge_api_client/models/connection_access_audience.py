from enum import StrEnum


class ConnectionAccessAudience(StrEnum):
    PERSONAL = "personal"
    PROJECTS = "projects"
    TENANT = "tenant"

    def __str__(self) -> str:
        return str(self.value)
