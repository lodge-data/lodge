from enum import StrEnum


class AppTemplateUpdateApplyDependenciesAdditionalProperty(StrEnum):
    TEMPLATE = "template"
    YOURS = "yours"

    def __str__(self) -> str:
        return str(self.value)
