from enum import StrEnum


class ConnectorCredentialsRotationReadWaitingReasonType0(StrEnum):
    LISTENER_PAUSED = "listener_paused"
    NO_LISTENER = "no_listener"

    def __str__(self) -> str:
        return str(self.value)
