"""A prepared join match digest survives the jsonb round trip of its identities.

Publication hashes each identity document and stores it in a jsonb column; the
resume check reads it back and hashes it again. jsonb rewrites numbers as
numeric text and reorders keys, so both sides hash one canonical form.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.tabular_mapping.materialization.join_match_integrity import (
    canonical_identity_json,
    new_match_digest,
    update_match_digest,
)

pytestmark = pytest.mark.integration

_IDENTITIES = [
    '{"team_id": 1e2}',
    '{"team_id": 100.0}',
    '{"team_id": 0.1000000000000000055511151231257827}',
    '{"team_id": -0.0}',
    '{"team_id": 12345678901234567890123}',
    '{"name": "Caf\\u00e9 \\"Nord\\"", "code": "x/y"}',
    '{"zz": [1.50e1, true, null], "a": {"b": 2, "a": 1}}',
]


@pytest.mark.parametrize("identity", _IDENTITIES)
def test_the_canonical_identity_is_the_same_after_jsonb(db_session: Session, identity: str) -> None:
    stored = canonical_identity_json(identity)
    returned = db_session.execute(
        text("SELECT CAST(:identity AS jsonb)::text"), {"identity": stored}
    ).scalar_one()

    assert canonical_identity_json(returned) == stored


def test_a_digest_over_round_tripped_rows_matches_the_published_one(db_session: Session) -> None:
    run_id, generation = uuid.uuid4(), uuid.uuid4()
    published = new_match_digest(run_id, generation, "f" * 64)
    verified = new_match_digest(run_id, generation, "f" * 64)
    for ordinal, identity in enumerate(_IDENTITIES):
        stored = canonical_identity_json(identity)
        update_match_digest(published, (0, ordinal, ordinal, "h", stored, None, None))
        returned = db_session.execute(
            text("SELECT CAST(:identity AS jsonb)::text"), {"identity": stored}
        ).scalar_one()
        update_match_digest(verified, (0, ordinal, ordinal, "h", returned, None, None))

    assert verified.hexdigest() == published.hexdigest()


def test_a_changed_identity_changes_the_digest() -> None:
    run_id, generation = uuid.uuid4(), uuid.uuid4()
    first = new_match_digest(run_id, generation, "f" * 64)
    second = new_match_digest(run_id, generation, "f" * 64)
    update_match_digest(first, (0, 0, 0, "h", '{"team_id": 100}', None, None))
    update_match_digest(second, (0, 0, 0, "h", '{"team_id": 101}', None, None))

    assert first.hexdigest() != second.hexdigest()
