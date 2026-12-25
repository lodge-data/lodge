from enum import StrEnum


class PublicAppPageEntitiesRelationshipDirection(StrEnum):
    INCOMING = "incoming"
    OUTGOING = "outgoing"

    def __str__(self) -> str:
        return str(self.value)
