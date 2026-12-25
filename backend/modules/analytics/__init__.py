"""PostHog product analytics and error tracking for the server.

``events`` holds the typed emitters; ``properties`` is the allowlist every
event passes. Nothing is sent unless ``LODGE_POSTHOG_API_KEY`` is set.
"""

from __future__ import annotations


def configure_analytics() -> bool:
    """Subscribe analytics to the domain-event bus when analytics is on.

    Called once per process (API lifespan, worker boot). Returns whether
    analytics is active.
    """

    from backend.modules.analytics.bus_subscriber import subscribe_analytics
    from backend.modules.analytics.client import is_active

    if not is_active():
        return False
    subscribe_analytics()
    return True
