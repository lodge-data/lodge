from enum import StrEnum


class SetupStepKey(StrEnum):
    AGENT = "agent"
    DATA = "data"
    FIRST_APP = "first_app"
    GOAL = "goal"
    TEAM = "team"

    def __str__(self) -> str:
        return str(self.value)
