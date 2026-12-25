from enum import StrEnum


class PathSegmentKind(StrEnum):
    FOLDER = "folder"
    FORMER_MEMBER = "former_member"
    FORMER_MEMBERS = "former_members"
    PERSONAL = "personal"

    def __str__(self) -> str:
        return str(self.value)
