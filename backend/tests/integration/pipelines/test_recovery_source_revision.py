"""Source-page fences catch value-preserving writes without old scratch ledgers."""

import pytest
from sqlalchemy import text

from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping.materialization.recovery_source_revision import (
    source_entity_revision,
)
from backend.tests.api.tabular.test_tabular_virtual_property_provenance import fixture

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "changed",
    [
        None,
        "entities",
        "entity_tabular_contributions",
        "entity_timeseries_source_refs",
        "missing_source",
    ],
)
def test_current_source_page_fences_row_versions(db_session, project, changed):
    entity, contribution, source, _, mapping, _, _, _ = fixture(db_session, project)
    table = db_session.get(DataTable, mapping.datatable_id)
    rows = [dict(entity_id=entity.id, contribution_id=contribution.id, source_id=source.id)]
    args = dict(mapping=mapping, table=table, rows=rows, claim_ids=[], check_cancel=lambda: None)
    db_session.commit()
    before = source_entity_revision(db_session, **args)
    db_session.commit()
    if changed == "missing_source":
        db_session.delete(source)
    elif changed:
        key = {
            "entities": entity.id,
            "entity_tabular_contributions": contribution.id,
            "entity_timeseries_source_refs": source.id,
        }[changed]
        db_session.execute(
            text(f"UPDATE {changed} SET updated_at=updated_at WHERE id=:id"), {"id": key}
        )
    db_session.commit()
    if changed == "missing_source":
        with pytest.raises(ValueError, match="coverage changed"):
            source_entity_revision(db_session, **args)
    else:
        after = source_entity_revision(db_session, **args)
        assert (before == after) == (changed is None)
    assert not db_session.dirty
