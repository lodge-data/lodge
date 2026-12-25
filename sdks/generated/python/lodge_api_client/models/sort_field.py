from enum import StrEnum


class SortField(StrEnum):
    CREATED_AT = "created_at"
    KIND = "kind"
    NAME = "name"
    SIZE_METRIC = "size_metric"
    UPDATED_AT = "updated_at"

    def __str__(self) -> str:
        return str(self.value)
