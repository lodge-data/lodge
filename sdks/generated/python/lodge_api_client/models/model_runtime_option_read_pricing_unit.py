from enum import StrEnum


class ModelRuntimeOptionReadPricingUnit(StrEnum):
    ACTIVE_REPLICA_HOUR = "active_replica_hour"
    INSTANCE_HOUR = "instance_hour"

    def __str__(self) -> str:
        return str(self.value)
