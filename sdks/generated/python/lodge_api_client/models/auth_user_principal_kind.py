from enum import StrEnum


class AuthUserPrincipalKind(StrEnum):
    GUEST = "guest"
    PUBLIC_APP = "public_app"
    SERVICE_ACCOUNT = "service_account"
    USER = "user"

    def __str__(self) -> str:
        return str(self.value)
