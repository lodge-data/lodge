from enum import StrEnum


class ModelRuntimeDefaultsReadComputeScopeType0(StrEnum):
    MODEL = "model"
    PROJECT = "project"
    TENANT = "tenant"

    def __str__(self) -> str:
        return str(self.value)
