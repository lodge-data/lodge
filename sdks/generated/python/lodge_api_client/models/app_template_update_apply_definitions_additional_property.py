from enum import StrEnum


class AppTemplateUpdateApplyDefinitionsAdditionalProperty(StrEnum):
    TEMPLATE = "template"
    YOURS = "yours"

    def __str__(self) -> str:
        return str(self.value)
