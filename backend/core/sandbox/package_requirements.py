"""Validate user-selected Python package requirements before resolution.

Package names are not restricted to a platform-maintained catalog. Direct
references are rejected because resolution must use the configured registry.
"""

from __future__ import annotations

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

MAX_REQUIREMENTS = 100
MAX_REQUIREMENT_LENGTH = 512


def parse_requirements(values: list[str]) -> list[Requirement]:
    """Parse registry requirements without allowing requirement-file directives."""
    if len(values) > MAX_REQUIREMENTS:
        raise ValueError(f"at most {MAX_REQUIREMENTS} package requirements are allowed")
    result: list[Requirement] = []
    names: set[str] = set()
    for value in values:
        if not isinstance(value, str) or not value or len(value) > MAX_REQUIREMENT_LENGTH:
            raise ValueError("invalid package requirement")
        if "\n" in value or "\r" in value or "\x00" in value:
            raise ValueError("package requirements must each occupy one line")
        try:
            requirement = Requirement(value)
        except InvalidRequirement as exc:
            raise ValueError(f"invalid package requirement: {value!r}") from exc
        if requirement.url:
            raise ValueError("direct package URLs are not supported")
        name = canonicalize_name(requirement.name)
        if name in names:
            raise ValueError(f"duplicate package requirement: {name}")
        names.add(name)
        result.append(requirement)
    return result
