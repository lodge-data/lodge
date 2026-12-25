"""Schema resolution chunks complete inputs without dropping tables or labels."""

import json
import uuid
from types import SimpleNamespace

from backend.core.tables.access.schema_markings import canonical_schema_markings


class MappingSession:
    def __init__(self):
        self.requests = []
        self.key = uuid.uuid4()

    def execute(self, _query, params):
        requests = json.loads(params["batch"])
        self.requests.append(requests)
        assert len(requests) <= 500
        assert all(len(item["markings"]) <= 50000 for item in requests)
        return [
            (item["table_id"], value, self.key) for item in requests for value in item["markings"]
        ]


def test_catalog_batch_keeps_the_table_after_the_receiver_limit():
    session = MappingSession()
    selections = [
        (
            SimpleNamespace(project_id=uuid.uuid4(), id=uuid.uuid4()),
            [{"name": "value", "access_markings": [str(uuid.uuid4())]}],
        )
        for _ in range(501)
    ]
    resolved = canonical_schema_markings(session, selections)
    assert len(resolved) == 501
    assert all(item == {"value": frozenset({str(session.key)})} for item in resolved)
    assert [len(requests) for requests in session.requests] == [500, 1]


def test_one_schema_keeps_the_marking_after_the_receiver_limit():
    session = MappingSession()
    values = [str(uuid.uuid4()) for _ in range(50001)]
    resolved = canonical_schema_markings(
        session,
        [
            (
                SimpleNamespace(project_id=uuid.uuid4(), id=uuid.uuid4()),
                [{"name": "value", "access_markings": values}],
            )
        ],
    )
    emitted = [
        value for requests in session.requests for item in requests for value in item["markings"]
    ]
    assert sorted(emitted) == sorted(values)
    assert resolved == [{"value": frozenset({str(session.key)})}]
