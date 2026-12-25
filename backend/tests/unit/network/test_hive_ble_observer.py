from __future__ import annotations

import json

import pytest

from edge.hive_ble_observer import (
    PresenceTracker,
    ScanResult,
    load_allowlist,
    presence_rows,
)


def test_allowlist_replaces_private_identifier_with_lodge_key(tmp_path) -> None:
    path = tmp_path / "ble-devices.json"
    path.write_text(
        json.dumps(
            {
                "devices": [
                    {
                        "identifier": "LOCAL-COREBLUETOOTH-UUID",
                        "device_key": "mark-phone",
                        "label": "Mark's phone",
                    }
                ]
            }
        )
    )
    allowlist = load_allowlist(path)
    rows = presence_rows(
        allowlist,
        {
            "LOCAL-COREBLUETOOTH-UUID": ScanResult(identifier="LOCAL-COREBLUETOOTH-UUID", rssi=-55),
            "NEIGHBOUR-UUID": ScanResult(identifier="NEIGHBOUR-UUID", rssi=-40),
        },
    )
    assert rows == [
        {
            "device_key": "mark-phone",
            "label": "Mark's phone",
            "present": True,
            "rssi": -55,
        }
    ]
    assert "LOCAL-COREBLUETOOTH-UUID" not in str(rows)
    assert "NEIGHBOUR-UUID" not in str(rows)


def test_completed_scan_reports_allowed_device_absent_when_not_seen(tmp_path) -> None:
    path = tmp_path / "ble-devices.json"
    path.write_text(
        json.dumps(
            {
                "devices": [
                    {
                        "identifier": "PHONE-UUID",
                        "device_key": "mark-phone",
                        "label": "Mark's phone",
                    }
                ]
            }
        )
    )
    rows = presence_rows(load_allowlist(path), {})
    assert rows[0]["present"] is False
    assert rows[0]["rssi"] is None


def test_absence_requires_consecutive_completed_misses(tmp_path) -> None:
    path = tmp_path / "ble-devices.json"
    path.write_text(
        json.dumps(
            {
                "devices": [
                    {
                        "identifier": "PHONE-UUID",
                        "device_key": "mark-phone",
                        "label": "Mark's phone",
                    }
                ]
            }
        )
    )
    tracker = PresenceTracker(load_allowlist(path), misses_before_absent=3)
    assert tracker.observe({}) == []
    assert tracker.observe({}) == []
    assert tracker.observe({}) == [
        {
            "device_key": "mark-phone",
            "label": "Mark's phone",
            "present": False,
            "rssi": None,
        }
    ]


def test_positive_sighting_is_immediate_and_resets_absence_debounce(tmp_path) -> None:
    path = tmp_path / "ble-devices.json"
    path.write_text(
        json.dumps(
            {
                "devices": [
                    {
                        "identifier": "PHONE-UUID",
                        "device_key": "mark-phone",
                        "label": "Mark's phone",
                    }
                ]
            }
        )
    )
    tracker = PresenceTracker(load_allowlist(path), misses_before_absent=2)
    tracker.observe({})
    rows = tracker.observe({"PHONE-UUID": ScanResult(identifier="PHONE-UUID", rssi=-52)})
    assert rows[0]["present"] is True
    assert tracker.observe({}) == []


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"devices": []},
        {"devices": [{}]},
        {
            "devices": [
                {"identifier": "same", "device_key": "one", "label": "One"},
                {"identifier": "same", "device_key": "two", "label": "Two"},
            ]
        },
    ],
)
def test_invalid_allowlist_fails_closed(tmp_path, payload: dict) -> None:
    path = tmp_path / "ble-devices.json"
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError):
        load_allowlist(path)
