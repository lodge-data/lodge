from enum import StrEnum


class DomainLandingWriteOpens(StrEnum):
    APP = "app"
    APPS_PAGE = "apps_page"

    def __str__(self) -> str:
        return str(self.value)
