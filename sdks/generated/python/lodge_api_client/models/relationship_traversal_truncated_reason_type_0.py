from enum import StrEnum


class RelationshipTraversalTruncatedReasonType0(StrEnum):
    MAX_DEPTH = "max_depth"
    MAX_EDGES = "max_edges"

    def __str__(self) -> str:
        return str(self.value)
