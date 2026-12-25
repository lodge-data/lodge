"""Current target absence is checked against scoped live contribution bindings."""

from types import SimpleNamespace

import pytest

from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.recovery_source_remainder import (
    verify_current_source_remainder,
)
from backend.tests.integration.ontology.test_recovery_relationship_evidence import seed

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("target_exists", [False, True])
def test_target_absence_is_proven_in_current_outputs(
    db_session, project, monkeypatch, target_exists
):
    args, _, _ = seed(db_session, project, monkeypatch)
    mapping, table = args["mapping"], args["table"]
    validation = MappingValidation(
        entity_type="person",
        identity_columns=["playerid"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=mapping.mapping_config["relationship_mappings"],
        aggregation="time_series",
        time_series_properties=mapping.mapping_config["time_series_properties"],
    )
    # The fixture isolates the absence phase. Source compilation, matching and
    # global coverage have separate integration tests; this is not a run certificate.
    graph = SimpleNamespace(
        counts=lambda: dict(pairs=1, matched=0, unmatched=1),
        remaining=lambda: iter(
            [
                [
                    dict(
                        kind="observed_with",
                        target=_row_key(table.id, {"playerid": 1 if target_exists else 999}),
                    )
                ]
            ]
        ),
    )
    proof = SimpleNamespace(entities=1, relationships=0, verify_source_coverage=lambda count: None)
    call = dict(
        mapping=mapping,
        table=table,
        pins=args["plan"],
        graph=graph,
        source_proof=proof,
        validation=validation,
        resolved=args["resolved"],
        check_cancel=lambda: None,
    )
    if target_exists:
        with pytest.raises(ValueError, match="target exists"):
            verify_current_source_remainder(db_session, **call)
    else:
        assert verify_current_source_remainder(db_session, **call) == dict(
            entities=1, relationships=0, unresolved=1
        )
    assert not db_session.dirty
