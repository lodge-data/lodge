from enum import StrEnum


class SelectorSpecKind(StrEnum):
    JSON = "json"
    SPARKPLUG = "sparkplug"

    def __str__(self) -> str:
        return str(self.value)
