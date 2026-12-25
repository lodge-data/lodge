from enum import StrEnum


class ModelAssetCreateTaskType(StrEnum):
    CLASSIFICATION = "classification"
    REGRESSION = "regression"
    VIDEO_EVENTS = "video_events"

    def __str__(self) -> str:
        return str(self.value)
