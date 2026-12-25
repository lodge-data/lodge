from enum import StrEnum


class EndpointHealthReadTransport(StrEnum):
    HTTPS_PUSH = "https_push"
    MQTT = "mqtt"

    def __str__(self) -> str:
        return str(self.value)
