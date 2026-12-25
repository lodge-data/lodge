from enum import StrEnum


class ModelInputBindingKind(StrEnum):
    DATATABLE = "datatable"
    VIDEO = "video"

    def __str__(self) -> str:
        return str(self.value)
