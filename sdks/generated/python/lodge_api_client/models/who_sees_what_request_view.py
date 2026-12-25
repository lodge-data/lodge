from enum import StrEnum


class WhoSeesWhatRequestView(StrEnum):
    PERSON = "person"
    RECORD = "record"
    SUMMARY = "summary"

    def __str__(self) -> str:
        return str(self.value)
