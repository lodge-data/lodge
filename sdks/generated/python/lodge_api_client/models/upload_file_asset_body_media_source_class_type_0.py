from enum import StrEnum


class UploadFileAssetBodyMediaSourceClassType0(StrEnum):
    IMPORTED = "imported"
    INFERRED = "inferred"
    OBSERVED = "observed"
    SIMULATED = "simulated"

    def __str__(self) -> str:
        return str(self.value)
