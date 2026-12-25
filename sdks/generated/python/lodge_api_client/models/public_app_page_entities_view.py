from enum import StrEnum


class PublicAppPageEntitiesView(StrEnum):
    FULL = "full"
    SUMMARY = "summary"

    def __str__(self) -> str:
        return str(self.value)
