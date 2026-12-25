from enum import StrEnum


class AppTemplateInstallSummaryTemplateStatus(StrEnum):
    AVAILABLE = "available"
    DELETED = "deleted"
    UNPUBLISHED = "unpublished"

    def __str__(self) -> str:
        return str(self.value)
