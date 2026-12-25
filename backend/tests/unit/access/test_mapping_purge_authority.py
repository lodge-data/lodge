import uuid
from unittest.mock import Mock

from backend.core.ontology.purge.mapping_authority import (
    handoff_surviving_entity_authority,
)


def test_entity_authority_handoff_normalizes_json_properties_to_jsonb() -> None:
    session = Mock()

    handoff_surviving_entity_authority(
        session,
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        mapping_id=uuid.uuid4(),
        entity_ids=[uuid.uuid4()],
    )

    statements = [str(call.args[0]) for call in session.execute.call_args_list]
    assert len(statements) == 2
    assert all("coalesce(e.properties::jsonb, '{}'::jsonb)" in sql for sql in statements)
    assert "coalesce((e.properties::jsonb)->'_tabular', '{}'::jsonb)" in statements[0]
