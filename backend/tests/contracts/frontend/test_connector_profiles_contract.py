"""Every connector the backend registers has a plain-language profile.

The Connections pages describe each connector from
``frontend/src/modules/connections/connectorProfiles.ts``: what it is, what it
reads, and a specific label for every change it can make. Communication and enterprise profiles
are kept in separate modules and included in that registry. A connector added
without one would fall back to generic text, so this fails until it is written.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from backend.core.connectors.security.grants import supported_actions
from backend.core.connectors.sources.registry import SourceRegistry

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[4]
PROFILES_TS = ROOT / "frontend/src/modules/connections/connectorProfiles.ts"
COMMUNICATION_TS = PROFILES_TS.with_name("connectorProfilesCommunication.ts")
WRITE_LABELS_TS = PROFILES_TS.with_name("connectorWriteActionLabels.ts")


def _block(source: str, name: str) -> str:
    start = source.index(f"export const {name}")
    end = source.index("\n};", start)
    return source[start:end]


def _labels(source: str, name: str) -> set[str]:
    return set(re.findall(r'^  "([^"]+)":', _block(source, name), flags=re.M))


def test_every_registered_connector_has_a_profile_with_reads() -> None:
    source = PROFILES_TS.read_text()
    main = _block(source, "CONNECTOR_PROFILES")
    assert "...COMMUNICATION_CONNECTOR_PROFILES" in main
    communication = _block(COMMUNICATION_TS.read_text(), "COMMUNICATION_CONNECTOR_PROFILES")
    assert "...ENTERPRISE_CONNECTOR_PROFILES" in main
    enterprise = _block(PROFILES_TS.with_name("connectorProfilesEnterprise.ts").read_text(), "ENTERPRISE_CONNECTOR_PROFILES")
    entries: dict[str, str] = {}
    for block in (main, communication, enterprise):
        for connector_type in re.findall(r"^  ([a-z0-9_]+): \{", block, flags=re.M):
            assert connector_type not in entries, f"duplicate profile: {connector_type}"
            entry = block[block.index(f"\n  {connector_type}: {{") :]
            entries[connector_type] = entry[: entry.index("\n  },")]
    registered = set(SourceRegistry.list_types())
    assert sorted(registered - entries.keys()) == [], "connectors with no profile"
    for connector_type in registered:
        entry = entries[connector_type]
        assert "reads: [" in entry and "defineText(" in entry.split("reads: [", 1)[1], (
            f"{connector_type} lists nothing it reads"
        )


def test_every_write_action_has_a_specific_label() -> None:
    assert 'from "./connectorWriteActionLabels"' in PROFILES_TS.read_text()
    source = WRITE_LABELS_TS.read_text()
    shared = _labels(source, "WRITE_ACTION_LABELS")
    specific = _labels(source, "CONNECTOR_WRITE_ACTION_LABELS")
    missing = []
    for connector_type in SourceRegistry.list_types():
        for action in supported_actions(connector_type):
            parts = action.split(".")
            if len(parts) != 3:
                continue  # "read", and named grants such as gmail.send with their own label
            _, record, operation = parts
            if (
                f"{connector_type}:{record}:{operation}" not in specific
                and f"{record}:{operation}" not in shared
            ):
                missing.append(action)
    assert missing == [], "write actions with no plain label"
