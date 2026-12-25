from enum import StrEnum


class RunPhase(StrEnum):
    OTHER = "other"
    QUEUED = "queued"
    RUNNING = "running"
    STALLED = "stalled"
    TERMINAL = "terminal"

    def __str__(self) -> str:
        return str(self.value)
