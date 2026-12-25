"""Run health says what happened and what to do, and keeps the stored error.

The fixtures are errors Run health showed on production as stored.
"""

from pathlib import Path

import pytest

from backend.core.public_errors import INTERNAL
from backend.modules.activity.attention_reasons import KNOWN_ERRORS, plain_reason

REPO = Path(__file__).resolve().parents[4]

KENPOM_401 = (
    "Connector sync failed: auth_revoked -- Client error '401 Unauthorized' for url "
    "'https://kenpom.com/api.php?endpoint=ratings&y=2027'\n"
    "For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/401"
)


def say(raw, kind="pipeline", label=None):
    return plain_reason(raw, kind=kind, label=label)


def test_a_provider_rejecting_the_key_names_the_provider_and_the_fix():
    reason = say(KENPOM_401, kind="connection", label="KenPom Ratings")

    assert reason.text == (
        "KenPom Ratings rejected the saved sign-in or key. Reconnect the connection or "
        "enter a new key."
    )
    assert reason.detail == KENPOM_401


@pytest.mark.parametrize(
    ("status", "start"),
    [
        (403, "Asana refused access."),
        (404, "Asana could not find something this connection reads."),
        (400, "Asana turned down Lodge's request (HTTP 400)."),
        (429, "Asana is limiting how often Lodge can read it."),
        (503, "Asana had a problem on its side."),
    ],
)
def test_a_bare_http_status_becomes_a_sentence(status, start):
    raw = f"Connector sync failed: schema_mismatch -- API returned HTTP {status}"

    reason = say(raw, kind="connection", label="Asana")

    assert reason.text.startswith(start)
    assert "schema_mismatch" not in reason.text


def test_a_pipeline_names_no_provider_it_cannot_know():
    reason = say("Connector sync failed: unknown -- API returned HTTP 404")

    assert reason.text.startswith("The source could not find")


def test_lodges_own_plain_message_loses_only_the_internal_prefix_and_shows_no_detail():
    message = (
        "Lodge could not read any of the selected Slack channels (C1, C2). Slack cannot "
        "find this channel, or the app cannot see it."
    )
    raw = f"Connector sync failed: permission_drift -- {message}"

    reason = say(raw, kind="connection", label="Slack")

    assert reason.text == message
    assert reason.detail is None


def test_a_status_prefixed_lodge_message_is_translated():
    raw = (
        "Connector sync failed: unknown -- 403: Connection is not active. "
        "Reconnect before using it."
    )

    assert say(raw).text.startswith("The account this step signs in with is disconnected.")


@pytest.mark.parametrize(
    ("raw", "start"),
    [
        ("Ontology inputs changed during the pipeline; start a new run", "The Data Map's kinds"),
        ("Ontology policy changed during the pipeline; start a new run", "The project's access"),
        (
            "No active tabular ontology mapping or row-agent projection is configured for "
            "this DataTable.",
            "This table is not mapped into the Data Map",
        ),
        (
            "1 active tabular ontology mapping was approved against an older table schema. "
            "Refresh the profile and approve a current mapping before materialization.",
            "The table's columns changed",
        ),
        (
            "latest-row reduction exceeded bounded native capacity; refusing an unbounded "
            "Python fallback",
            "This table was too large",
        ),
        (
            "materialization worker has less than 128 MiB of safe native memory headroom",
            "Lodge's loading worker was short on memory",
        ),
        (
            "component judge failed (SpendLimitExceededError); holding the run",
            "The AI review of possible duplicates reached this workspace's AI spending limit",
        ),
        (
            "component judge failed (TimeoutError); holding the run",
            "The AI review of possible duplicates failed",
        ),
        ("operator cancelled the pipeline run", "Someone cancelled this run."),
        (
            "2 of 5 business outcome assertions failed",
            "2 of 5 checks in this pipeline's test scenario did not hold.",
        ),
    ],
)
def test_lodges_internal_errors_are_worded_for_the_reader(raw, start):
    reason = say(raw)

    assert reason.text.startswith(start)
    assert reason.detail == raw


def test_an_unknown_exception_is_not_shown_as_the_reason():
    raw = "KeyError: 'channel'"

    reason = say(raw)

    assert reason.text == INTERNAL
    assert reason.detail == raw


def test_a_traceback_is_scrubbed_and_not_repeated_as_detail():
    raw = (
        "Traceback (most recent call last):\n"
        '  File "/app/backend/workers/x.py", line 3, in run\n'
        "KeyError: 'channel'"
    )

    reason = say(raw)

    assert reason.text == INTERNAL
    assert reason.detail is None


def test_a_secret_in_the_stored_error_never_reaches_text_or_detail():
    raw = (
        "Connector sync failed: auth_revoked -- Client error '401 Unauthorized' for url "
        "'https://kenpom.com/api.php?endpoint=ratings&api_key=k3y-value-123'"
    )

    reason = say(raw, kind="connection", label="KenPom Ratings")

    assert "k3y-value-123" not in reason.text
    assert "k3y-value-123" not in reason.detail
    assert "[REDACTED]" in reason.detail


def test_a_plain_sentence_with_no_prefix_is_shown_as_is_without_detail():
    reason = say("Connect an account with the access this step needs.")

    assert reason.text == "Connect an account with the access this step needs."
    assert reason.detail is None


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_no_stored_error_gives_no_reason(raw):
    assert say(raw) is None


@pytest.mark.parametrize("known", KNOWN_ERRORS, ids=lambda known: known.phrase[:40])
def test_every_translated_phrase_is_still_raised_where_it_says(known):
    source = (REPO / known.source).read_text()

    assert known.phrase in source, (
        f"{known.source} no longer raises {known.phrase!r}. Update KNOWN_ERRORS in "
        "backend/modules/activity/attention_reasons.py to match the new wording."
    )
