"""Deployment-owned road-routing configuration."""

from pydantic import BaseModel, field_validator


class RoutingSettings(BaseModel):
    # This endpoint cannot come from operation input. The default is local so
    # project coordinates leave a deployment only after explicit configuration.
    route_planner_osrm_url: str = "http://127.0.0.1:5000"
    route_planner_timeout_seconds: float = 20.0

    @field_validator("route_planner_timeout_seconds")
    @classmethod
    def _validate_route_planner_timeout_seconds(cls, value: float) -> float:
        if not 1 <= value <= 120:
            raise ValueError("route_planner_timeout_seconds must be in [1, 120]")
        return value


__all__ = ["RoutingSettings"]
