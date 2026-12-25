"""Historical full page proofs authenticate candidates after scratch reclamation."""

from dataclasses import replace

import pytest
from sqlalchemy import text

from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_entities import (
    verify_retained_entity_page,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_saved_entities import (
    authenticate_saved_entity_page,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_verification import (
    _proof,
    entity_proof_context,
)
from backend.tests.integration.ontology.test_recovery_entity_values import seed_values

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "damage", [None, "shadow", "representative", "revision", "contract", "digest", "order", "scope"]
)
def test_saved_page_requires_exact_original_evidence_without_rewriting_outputs(
    db_session, project, monkeypatch, damage
):
    args, entity = seed_values(db_session, project, monkeypatch)
    assert verify_retained_entity_page(db_session, **args) == 1
    binding = args["page"].rows[0]
    saved = _proof(
        args["page"],
        (),
        start=0,
        contract=entity_proof_context(args["projection_envelope"], args["validation"]),
    )
    mapping, table = args["mapping"], args["table"]
    pins = dict(
        source_transaction_id=str(table.live_transaction_id),
        mapping_fingerprint=mapping_content_fingerprint(mapping),
        schema_fingerprint=mapping.schema_fingerprint,
    )
    for name in ("tabular_materialization_prepared_rows", "tabular_materialization_run_entities"):
        db_session.execute(
            text(f"DELETE FROM {name} WHERE run_id=:run"), {"run": binding["run_id"]}
        )
    if damage == "shadow":
        # Timestamp-preserving changes must still fail because the payload is hashed.
        db_session.execute(
            text(
                "UPDATE entities SET properties=CAST(properties AS jsonb) "
                "|| CAST(:change AS jsonb) WHERE id=:id"
            ),
            {"id": entity.id, "change": '{"score":999}'},
        )
    elif damage == "representative":
        db_session.execute(
            text(
                "UPDATE entity_tabular_contributions SET source_columns=source_columns "
                "|| CAST(:change AS jsonb) WHERE id=:id"
            ),
            {"id": binding["contribution_id"], "change": '{"extra":true}'},
        )
    elif damage == "revision":
        db_session.execute(
            text("UPDATE entities SET updated_at=updated_at + interval '1 second' WHERE id=:id"),
            {"id": entity.id},
        )
    elif damage == "scope":
        db_session.execute(
            text("UPDATE entities SET tenant_id=NULL WHERE id=:id"), {"id": entity.id}
        )
    db_session.commit()
    kwargs = {key: value for key, value in args.items() if key != "page"}
    kwargs.update(pins=pins, saved=saved, source_order=[(0, binding["row_key"])])
    if damage == "contract":
        kwargs["validation"] = replace(args["validation"], name_template="Changed")
    elif damage == "digest":
        kwargs["saved"] = {**saved, "digest": "0" * 64}
    elif damage == "order":
        kwargs["source_order"] = [(1, binding["row_key"])]
    query = text("SELECT to_jsonb(e),ctid::text FROM entities e WHERE id=:id")
    before = db_session.execute(query, {"id": entity.id}).one()
    if damage:
        with pytest.raises(ValueError, match="proof|previously verified"):
            authenticate_saved_entity_page(db_session, **kwargs)
    else:
        evidence = authenticate_saved_entity_page(db_session, **kwargs)
        assert evidence == [
            dict(
                identity_values=binding["identity_filter"],
                representative=binding["identity_filter"],
                shadows={"score": 3},
            )
        ]
    assert not db_session.dirty
    db_session.commit()
    assert db_session.execute(query, {"id": entity.id}).one() == before
