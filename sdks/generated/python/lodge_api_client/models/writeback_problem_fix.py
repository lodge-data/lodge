from enum import StrEnum


class WritebackProblemFix(StrEnum):
    ALLOW_EDITS = "allow_edits"
    PICK_COLUMN = "pick_column"
    RECONNECT = "reconnect"
    REVIEW = "review"

    def __str__(self) -> str:
        return str(self.value)
