from enum import StrEnum


class RejectedMessageReadTransport(StrEnum):
    HTTP = "http"
    MQTT = "mqtt"

    def __str__(self) -> str:
        return str(self.value)
