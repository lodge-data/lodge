from enum import StrEnum


class ModelInputBindingRole(StrEnum):
    CONTEXT = "context"
    EVALUATION = "evaluation"
    PREDICTION = "prediction"
    TRAIN = "train"

    def __str__(self) -> str:
        return str(self.value)
