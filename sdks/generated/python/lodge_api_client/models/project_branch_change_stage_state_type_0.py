from enum import StrEnum


class ProjectBranchChangeStageStateType0(StrEnum):
    COMMITTED = "committed"
    DELETED = "deleted"
    MODIFIED = "modified"
    STAGED = "staged"
    UNTRACKED = "untracked"

    def __str__(self) -> str:
        return str(self.value)
