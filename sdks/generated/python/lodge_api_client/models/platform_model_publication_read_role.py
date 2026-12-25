from enum import StrEnum


class PlatformModelPublicationReadRole(StrEnum):
    ENTITY_ENCODER = "entity_encoder"
    ENTITY_EXTRACTOR = "entity_extractor"
    RESOLUTION_SCORER = "resolution_scorer"

    def __str__(self) -> str:
        return str(self.value)
