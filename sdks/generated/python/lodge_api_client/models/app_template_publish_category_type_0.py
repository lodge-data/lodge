from enum import StrEnum


class AppTemplatePublishCategoryType0(StrEnum):
    FINANCE = "finance"
    INVENTORY = "inventory"
    OPERATIONS = "operations"
    PEOPLE = "people"
    PROJECTS = "projects"
    SALES = "sales"
    SERVICE = "service"

    def __str__(self) -> str:
        return str(self.value)
