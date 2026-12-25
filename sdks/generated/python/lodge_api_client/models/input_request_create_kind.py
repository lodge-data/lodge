from enum import StrEnum


class InputRequestCreateKind(StrEnum):
    CHOOSE = "choose"
    CONFIRM = "confirm"
    FREE_TEXT = "free_text"
    INVITE = "invite"

    def __str__(self) -> str:
        return str(self.value)
