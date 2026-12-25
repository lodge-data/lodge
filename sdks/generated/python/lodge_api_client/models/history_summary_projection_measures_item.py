from enum import StrEnum


class HistorySummaryProjectionMeasuresItem(StrEnum):
    ENTITY_COUNT = "entity_count"
    GROUP_CHANGE_COUNT = "group_change_count"
    GROUP_COUNT = "group_count"
    OBSERVATION_COUNT = "observation_count"
    WINDOW_ENTITY_COUNT = "window_entity_count"

    def __str__(self) -> str:
        return str(self.value)
