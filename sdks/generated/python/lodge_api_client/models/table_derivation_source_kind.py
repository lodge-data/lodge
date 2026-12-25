from enum import StrEnum


class TableDerivationSourceKind(StrEnum):
    DATATABLE = "datatable"
    DOCUMENT = "document"
    FILE = "file"

    def __str__(self) -> str:
        return str(self.value)
