"""SQL floors include actual predicate fields without unrelated JSON properties."""

import pytest

from backend.core.agent.project_sql_evidence import referenced_fields
from backend.core.agent.project_sql_relations import ENTITY_RELATIONS


@pytest.mark.parametrize(
    "sql,expected",
    [
        ("SELECT count(*) FROM ontology_entities", set()),
        (
            "SELECT label FROM ontology_entities WHERE properties->>'risk'='secret' "
            "GROUP BY label ORDER BY properties->>'rank'",
            {"column:label", "risk", "rank"},
        ),
        (
            "SELECT count(*) FROM ontology_entities n JOIN ontology_entities p "
            "ON n.properties->>'parent'=p.properties->>'key'",
            {"parent", "key"},
        ),
        (
            "WITH x AS (SELECT properties->>'risk' risk FROM ontology_entities) "
            "SELECT count(*) FROM x WHERE risk='secret'",
            {"risk"},
        ),
        ("SELECT to_jsonb(n) FROM ontology_entities n", None),
        ("SELECT n.* FROM ontology_entities n", None),
        ("SELECT properties->label FROM ontology_entities", None),
        ("SELECT properties->>'canonical_name' FROM ontology_entities", {"canonical_name"}),
    ],
)
def test_referenced_fields(sql, expected):
    schema = {
        "ontology_entities": [c["name"] for c in ENTITY_RELATIONS["ontology_entities"]["columns"]]
    }
    assert referenced_fields(sql, schema)["ontology_entities"] == expected
