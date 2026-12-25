from enum import StrEnum


class SetupStepStatus(StrEnum):
    DONE = "done"
    TODO = "todo"

    def __str__(self) -> str:
        return str(self.value)
