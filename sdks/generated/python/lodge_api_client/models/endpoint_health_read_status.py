from enum import StrEnum


class EndpointHealthReadStatus(StrEnum):
    DISCONNECTED = "disconnected"
    FAILING = "failing"
    HEALTHY = "healthy"
    QUIET = "quiet"
    STALLED = "stalled"
    THROTTLED = "throttled"
    WAITING = "waiting"

    def __str__(self) -> str:
        return str(self.value)
