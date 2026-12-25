from enum import StrEnum


class ListFolderChildrenSort(StrEnum):
    CREATED = "created"
    KIND = "kind"
    MODIFIED = "modified"
    NAME = "name"
    SIZE = "size"

    def __str__(self) -> str:
        return str(self.value)
