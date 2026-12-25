from enum import StrEnum


class LibraryItemTransfersItem(StrEnum):
    COPY = "copy"
    DOWNLOAD = "download"

    def __str__(self) -> str:
        return str(self.value)
