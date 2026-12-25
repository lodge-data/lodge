"""Hooks a source implements when the provider needs more than credentials.

Some providers must be told about Lodge after a connection exists (where to
send replies, callbacks), push events for every connection, or only work for
organizations Lodge has set up. ``Source`` inherits these defaults; a source
overrides only the hooks its provider needs.
"""

from __future__ import annotations

from typing import Any, ClassVar


class ProviderSetupHooks:
    def connection_setup(self, connector: Any) -> list[dict[str, Any]]:
        """What the provider still needs from Lodge after the connection exists.

        Each item is ``{"key", "label", "value", "instructions", "status",
        "can_apply"}``: a value to give the provider (a callback URL, say),
        plain-language steps for where to put it, whether the provider already
        has it (``done``/``todo``/``unavailable``), and whether Lodge can set it
        through the provider's API. An item may add ``input``
        (``{"secret", "placeholder"}``) to ask the user to paste a value that
        only the provider can show. Called after ``bind_runtime``.
        """
        return []

    def apply_connection_setup(self, connector: Any, key: str, value: str | None = None) -> None:
        """Finish one ``connection_setup`` item.

        Items with an ``input`` are finished with the ``value`` the user pasted
        (a secret the provider shows once, say). Items without one are set
        through the provider's API and receive ``value=None``.
        """
        raise ValueError("This connection has no step Lodge can finish for you.")

    #: The provider always pushes events (replies, status updates) for every
    #: connection, so there is no per-connection ``webhook_enabled`` switch.
    ALWAYS_RECEIVES_WEBHOOKS: ClassVar[bool] = False

    @classmethod
    def receives_webhooks(cls, config: dict[str, Any]) -> bool:
        return cls.ALWAYS_RECEIVES_WEBHOOKS or config.get("webhook_enabled") is True

    @classmethod
    def check_project_eligibility(cls, session: Any, project: Any) -> None:
        """Raise ``ValueError`` when this project's organization cannot use the type.

        Called before a connection is created, so a connection that could
        never work is refused with an explanation instead of failing later.
        """
        return None

    @classmethod
    def _overrides(cls, name: str) -> bool:
        own_classes = cls.__mro__[: cls.__mro__.index(ProviderSetupHooks)]
        return any(name in vars(klass) for klass in own_classes)

    @classmethod
    def has_eligibility_check(cls) -> bool:
        return cls._overrides("check_project_eligibility")

    @classmethod
    def has_connection_setup(cls) -> bool:
        return cls._overrides("connection_setup")
