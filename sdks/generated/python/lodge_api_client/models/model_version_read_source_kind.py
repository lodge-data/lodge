from enum import StrEnum


class ModelVersionReadSourceKind(StrEnum):
    MANAGED_IMPORT = "managed_import"
    TRAINING_RUN = "training_run"
    UPLOADED_ARTIFACT = "uploaded_artifact"

    def __str__(self) -> str:
        return str(self.value)
