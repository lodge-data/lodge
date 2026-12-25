from enum import StrEnum


class GraphLayer(StrEnum):
    ALL = "all"
    OPERATIONAL = "operational"
    WORLD = "world"

    def __str__(self) -> str:
        return str(self.value)
