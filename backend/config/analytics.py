from urllib.parse import urlsplit

from pydantic import field_validator
from pydantic_settings import BaseSettings


class AnalyticsSettings(BaseSettings):
    """PostHog product analytics and error tracking.

    Nothing is sent unless ``posthog_api_key`` is set and ``posthog_enabled`` is
    true. The key is a PostHog project key (``phc_...``): it can only write
    events, and the browser bundle carries the same key, so it is not a secret.
    """

    posthog_api_key: str = ""
    posthog_host: str = "https://us.i.posthog.com"
    #: Deployment-wide switch. The browser reads it from ``/api/auth/me`` too,
    #: so turning it off stops the web app without a rebuild.
    posthog_enabled: bool = True
    #: Sent on every event so one PostHog project can separate deployments.
    posthog_environment: str = "production"

    @field_validator("posthog_host")
    @classmethod
    def _https_host(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("posthog_host must be an https URL with a host")
        return value.rstrip("/")

    @property
    def posthog_active(self) -> bool:
        return self.posthog_enabled and bool(self.posthog_api_key.strip())
