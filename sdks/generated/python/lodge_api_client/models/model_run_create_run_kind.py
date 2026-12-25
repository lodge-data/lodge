from enum import StrEnum


class ModelRunCreateRunKind(StrEnum):
    BATCH_PREDICT = "batch_predict"
    EVALUATE = "evaluate"
    TRAIN = "train"

    def __str__(self) -> str:
        return str(self.value)
