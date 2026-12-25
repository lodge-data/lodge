from enum import StrEnum


class ModelComputeCapacityReadPolicyScope(StrEnum):
    PROJECT = "project"
    TENANT = "tenant"

    def __str__(self) -> str:
        return str(self.value)
