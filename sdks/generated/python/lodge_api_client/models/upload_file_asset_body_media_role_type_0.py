from enum import StrEnum


class UploadFileAssetBodyMediaRoleType0(StrEnum):
    AFTER = "after"
    BEFORE = "before"
    PREVIEW = "preview"
    SINGLE = "single"

    def __str__(self) -> str:
        return str(self.value)
