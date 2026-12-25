from enum import StrEnum


class IdentifierMatchMatchedVia(StrEnum):
    DIRECT = "direct"
    MERGED_MEMBER = "merged_member"

    def __str__(self) -> str:
        return str(self.value)
