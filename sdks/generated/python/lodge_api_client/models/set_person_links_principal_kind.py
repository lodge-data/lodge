from enum import StrEnum


class SetPersonLinksPrincipalKind(StrEnum):
    GUEST = "guest"
    SERVICE_ACCOUNT = "service_account"
    USER = "user"

    def __str__(self) -> str:
        return str(self.value)
