from enum import StrEnum


class LibraryItemItemType(StrEnum):
    ASSET = "asset"
    FOLDER = "folder"
    SHORTCUT = "shortcut"

    def __str__(self) -> str:
        return str(self.value)
