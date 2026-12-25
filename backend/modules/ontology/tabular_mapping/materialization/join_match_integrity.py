"""Detect alteration of a complete, worker-owned join-match generation."""

import hashlib
import json
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

_PAGE = 5_000


def new_match_digest(run_id: uuid.UUID, generation: uuid.UUID, fingerprint: str):
    value = hashlib.sha256(b"lodge-prepared-join-matches-v2\0")
    value.update(run_id.bytes + generation.bytes + fingerprint.encode("ascii"))
    return value


def canonical_identity_json(identity_json: str) -> str:
    """The identity document in a form that a jsonb round trip does not change.

    jsonb keeps a number as Postgres ``numeric`` text (``1e2`` comes back as
    ``100``, ``100.0`` keeps its scale) and reorders keys, and a float parse
    would lose digits. Numbers are therefore parsed as decimals and written as
    numeric text, keys are sorted and separators fixed. Publication stores this
    text, and both the digest it records and the check that verifies it hash
    this text, so an unaltered generation always verifies.
    """

    return _encode(
        json.loads(
            identity_json,
            parse_float=Decimal,
            parse_int=Decimal,
            parse_constant=_reject_constant,
        )
    )


def _reject_constant(name: str) -> Any:
    raise ValueError(f"identity value {name} is not JSON")


def _encode(value: Any) -> str:
    if isinstance(value, dict):
        items = sorted(value.items())
        return "{" + ",".join(f"{_encode(key)}:{_encode(item)}" for key, item in items) + "}"
    if isinstance(value, list):
        return "[" + ",".join(_encode(item) for item in value) + "]"
    if isinstance(value, Decimal):
        return format(value.copy_abs() if value.is_zero() else value, "f")
    return json.dumps(value, ensure_ascii=False)


def update_match_digest(value: Any, row: tuple[Any, ...]) -> None:
    """Add one match row whose identity is the canonical text above."""

    rel, source, ordinal, identity_hash, identity, start, end = row
    encoded = (
        json.dumps(
            [rel, source, ordinal, identity_hash, start, end],
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        + b"\0"
        + canonical_identity_json(str(identity)).encode("utf-8")
    )
    value.update(len(encoded).to_bytes(8, "big") + encoded)


def match_digest_valid(
    session: Session,
    *,
    run_id: uuid.UUID,
    generation: uuid.UUID,
    fingerprint: str,
    expected: str,
) -> bool:
    if len(expected) != 64:
        return False
    value = new_match_digest(run_id, generation, fingerprint)
    result = session.execute(
        text(
            "SELECT relationship_ordinal,source_ordinal,first_join_ordinal,identity_hash,"
            "identity_json::text,valid_from_us,valid_to_us FROM "
            "tabular_materialization_prepared_join_matches "
            "WHERE run_id=:run AND generation=:generation "
            "ORDER BY relationship_ordinal,source_ordinal,first_join_ordinal"
        ).execution_options(stream_results=True, yield_per=_PAGE),
        {"run": run_id, "generation": generation},
    )
    try:
        while rows := result.fetchmany(_PAGE):
            for row in rows:
                update_match_digest(value, tuple(row))
    finally:
        result.close()
    return value.hexdigest() == expected
