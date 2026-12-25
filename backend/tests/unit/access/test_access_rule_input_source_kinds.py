"""Every rule source kind is classified for grant_rule_reads_inputs (migration 0877).

Revoking an input approval withdraws at once only the grants of rules that SQL
classifies as reading approved records. A source kind added to the rule model
without a decision here could leave its grants in force until the next
refresh, so adding one fails this test until it is classified.
"""

from __future__ import annotations

import inspect
import typing
from pathlib import Path

from pydantic import BaseModel

from backend.modules.permissions.data_access import rules

# Sources that read approved record content: the SQL function must name them.
_READS_RECORDS = {"linked_entity", "field", "identifier", "record_id", "related"}
# Sources that read no records. Claims, roles, groups, capabilities and direct
# grants change through their own tables, whose triggers withdraw first.
# "alternatives" only nests other expressions, which are classified themselves.
_READS_NO_RECORDS = {"constant", "claim", "alternatives", "direct", "role", "group", "capability"}

_SQL = (
    Path(__file__).parents[3] / "migrations" / "sql" / "0877_input_change_grant_scope.sql"
).read_text()


def _source_kinds() -> set[str]:
    kinds: set[str] = set()
    for _, model in inspect.getmembers(rules, inspect.isclass):
        if not issubclass(model, BaseModel) or "source" not in model.model_fields:
            continue
        annotation = model.model_fields["source"].annotation
        if typing.get_origin(annotation) is typing.Literal:
            kinds.update(typing.get_args(annotation))
    return kinds


def test_every_source_kind_is_classified():
    assert _source_kinds() == _READS_RECORDS | _READS_NO_RECORDS


def test_sql_names_exactly_the_record_reading_sources():
    function = _SQL[: _SQL.index("$fn$;")]
    named = {kind for kind in _source_kinds() if f'@.source == "{kind}"' in function}
    assert named == _READS_RECORDS
