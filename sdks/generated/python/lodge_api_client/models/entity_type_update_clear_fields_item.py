from enum import StrEnum


class EntityTypeUpdateClearFieldsItem(StrEnum):
    AVATAR_PROPERTY = "avatar_property"
    COLOR = "color"
    GEO_BINDING = "geo_binding"
    GEO_TRACK_BINDING = "geo_track_binding"
    ICON = "icon"
    PARENT_TYPE = "parent_type"
    SUMMARY_CARD = "summary_card"
    TIME_BINDING = "time_binding"

    def __str__(self) -> str:
        return str(self.value)
