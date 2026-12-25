from enum import StrEnum


class AppTemplatePublishVisibility(StrEnum):
    EVERYONE = "everyone"
    ORGANIZATION = "organization"

    def __str__(self) -> str:
        return str(self.value)
