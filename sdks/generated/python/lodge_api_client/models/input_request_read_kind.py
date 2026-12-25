from enum import StrEnum


class InputRequestReadKind(StrEnum):
    CHOOSE = "choose"
    CONFIRM = "confirm"
    CONNECT = "connect"
    FREE_TEXT = "free_text"
    INVITE = "invite"

    def __str__(self) -> str:
        return str(self.value)
