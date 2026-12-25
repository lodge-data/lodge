"""What approving a change also approves reads as advice until the change is
approved, then as a report of what approval covered."""

import uuid
from types import SimpleNamespace

from backend.modules.permissions.access_changes.input_sources import (
    MappingSource,
    approval_sentence,
)
from backend.modules.permissions.access_changes.reads import _reworded

_ROSTER = MappingSource(uuid.uuid4(), "Roster", ("manages",), uuid.uuid4())
_DRAFT = MappingSource(uuid.uuid4(), "Draft roster", ("manages",), None)
_OTHER = MappingSource(uuid.uuid4(), "Staff list", ("manages",), None)


def test_a_pending_change_advises_whether_to_trust_the_mapping():
    assert approval_sentence("Managers see their athletes", [_ROSTER], approved=False) == (
        "Approving also approves the records “Managers see their athletes” reads today, "
        "and the mapping “Roster” that links them. That covers every later sync of the "
        "mapping until someone changes it, so approve only if you trust everyone who "
        "edits its table."
    )


def test_an_approved_change_reports_what_approval_covered():
    assert approval_sentence("Managers see their athletes", [_ROSTER], approved=True) == (
        "Approving also approved the records “Managers see their athletes” read at the "
        "time, and the mapping “Roster” that links them. That covers every later sync of "
        "the mapping until someone changes it."
    )


def test_unreviewed_mappings_agree_with_their_number():
    one = approval_sentence("Rule", [_DRAFT], approved=False)
    assert one.endswith(
        "The mapping “Draft roster” has no reviewed revision yet. "
        "Rows it adds later wait for a separate review."
    )
    two = approval_sentence("Rule", [_DRAFT, _OTHER], approved=True)
    assert two.endswith(
        "The mappings “Draft roster”, “Staff list” had no reviewed revision yet. "
        "Rows they add later wait for a separate review."
    )


def _preview(message: str) -> dict:
    return {
        "status": "succeeded",
        "result": {
            "warnings": [],
            "rules": [],
            "inputs": [
                {
                    "rule": "g",
                    "name": "Managers see their athletes",
                    "message": message,
                    "sources": [_ROSTER.as_json()],
                }
            ],
        },
    }


def _row(status: str) -> SimpleNamespace:
    return SimpleNamespace(status=status, project_id=uuid.uuid4(), operations=[])


def test_a_stored_preview_reads_in_the_tense_of_its_change():
    stored = approval_sentence("Managers see their athletes", [_ROSTER], approved=False)
    for status in ("applied", "reverted"):
        read = _reworded(_row(status), _preview(stored), lambda _: None)  # type: ignore[arg-type]
        assert read["result"]["inputs"][0]["message"].startswith("Approving also approved")
    for status in ("pending", "rejected"):
        read = _reworded(_row(status), _preview(stored), lambda _: None)  # type: ignore[arg-type]
        assert read["result"]["inputs"][0]["message"] == stored
