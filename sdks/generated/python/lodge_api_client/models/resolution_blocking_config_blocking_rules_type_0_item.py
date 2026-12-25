from enum import StrEnum


class ResolutionBlockingConfigBlockingRulesType0Item(StrEnum):
    CANONICAL_NAME_NORMALIZED = "canonical_name_normalized"
    EMBEDDING_ANN = "embedding_ann"
    NAME_ABBREVIATION = "name_abbreviation"
    NAME_TRIGRAM = "name_trigram"
    WEAK_IDENTIFIER = "weak_identifier"

    def __str__(self) -> str:
        return str(self.value)
