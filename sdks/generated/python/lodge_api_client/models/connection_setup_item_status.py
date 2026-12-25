from enum import StrEnum


class ConnectionSetupItemStatus(StrEnum):
    DONE = "done"
    TODO = "todo"
    UNAVAILABLE = "unavailable"

    def __str__(self) -> str:
        return str(self.value)
