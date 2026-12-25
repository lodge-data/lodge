"""Global source proof rejects duplicate output bindings across page boundaries."""

import sqlite3
import uuid
from contextlib import closing
from types import SimpleNamespace

import pytest

from backend.modules.ontology.tabular_mapping.materialization.recovery_source_proof import (
    SourceOutputProof,
)


def test_source_coverage_and_relationship_bindings_are_exact():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE sources(key BLOB PRIMARY KEY)")
        key = "ab" * 32
        db.execute("INSERT INTO sources VALUES (?)", (bytes.fromhex(key),))
        proof = SourceOutputProof(SimpleNamespace(db=db), lambda: None)
        row = dict(
            row_key=key,
            entity_id=uuid.uuid4(),
            contribution_id=uuid.uuid4(),
            source_id=uuid.uuid4(),
        )
        claim = uuid.uuid4()
        proof.record_entity_page([row], [claim], "cd" * 32)
        proof.verify_source_coverage(1)
        pages = list(proof.entity_pages())
        assert pages == [([{k: str(v) for k, v in row.items()}], [str(claim)], "cd" * 32)]
        source = dict(row_key=key, entity_id=row["entity_id"], id=row["contribution_id"])
        proof.require_relationship_sources([dict(source=source)])
        edge = str(uuid.uuid4())
        proof.record_relationship_page([dict(id=edge, source=source)], "ef" * 32)
        assert list(proof.coverage("relationships")) == [(edge,)]
        assert list(proof.coverage("claims")) == [(str(claim),)]
        assert list(proof.coverage("entities")) == [
            (key, str(row["contribution_id"]), str(row["entity_id"]))
        ]
        assert list(proof.relationship_pages()) == [("", edge, 1, "ef" * 32)]
        with pytest.raises(ValueError, match="outside verified"):
            proof.require_relationship_sources([dict(source={**source, "id": uuid.uuid4()})])
        with pytest.raises(ValueError, match="cover"):
            proof.verify_source_coverage(2)


@pytest.mark.parametrize(
    "repeated", ["row_key", "entity_id", "contribution_id", "source_id", "claim"]
)
def test_repeated_output_across_pages_invalidates_the_proof(repeated):
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE sources(key BLOB PRIMARY KEY)")
        proof = SourceOutputProof(SimpleNamespace(db=db), lambda: None)
        row = dict(
            row_key="ab" * 32,
            entity_id=uuid.uuid4(),
            contribution_id=uuid.uuid4(),
            source_id=uuid.uuid4(),
        )
        claim = uuid.uuid4()
        proof.record_entity_page([row], [claim], "cd" * 32)
        next_row = dict(
            row_key="de" * 32,
            entity_id=uuid.uuid4(),
            contribution_id=uuid.uuid4(),
            source_id=uuid.uuid4(),
        )
        if repeated != "claim":
            next_row[repeated] = row[repeated]
        with pytest.raises(ValueError, match="repeats"):
            proof.record_entity_page(
                [next_row], [claim if repeated == "claim" else uuid.uuid4()], "ef" * 32
            )
        with pytest.raises(ValueError, match="invalid"):
            list(proof.entity_pages())
