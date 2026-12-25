"""Current source bindings cannot borrow reclaimed checkpoint completion."""

from uuid import uuid4

import pytest

from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_filter_key,
    _row_key,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_binding import (
    read_timeline_binding,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_spool import (
    timeline_digest_spool,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_store import (
    PREPARED_TIME_SERIES_SHADOWS,
)
from backend.tests.api.tabular.test_tabular_virtual_property_provenance import fixture

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "damage",
    [
        None,
        "source",
        "mapping",
        "unsealed",
        "value",
        "identity",
        "transaction",
        "tenant",
        "filter",
        "entity",
        "duplicate",
        "error",
        "relationship",
    ],
)
def test_current_binding_requires_complete_pinned_source(db_session, project, tmp_path, damage):
    entity, contribution, source, _, mapping, _, _, tx = fixture(db_session, project)
    table = db_session.get(DataTable, mapping.datatable_id)
    table.live_transaction_id = tx.id
    mapping.mapping_config = {**mapping.mapping_config, "row_filter": {"isoffense": False}}
    representative = {"playerid": 1, "fullname": "A Player", "isoffense": False}
    source.identity_filter = {"playerid": 1, "isoffense": False}
    source.identity_filter_key = _identity_filter_key(source.identity_filter)
    contribution.row_key = _row_key(table.id, {"playerid": 1})
    contribution.source_columns = representative
    db_session.add_all([table, mapping, source, contribution])
    db_session.commit()
    pins = dict(
        source_transaction_id=str(tx.id),
        mapping_fingerprint=mapping_content_fingerprint(mapping),
        schema_fingerprint=mapping.schema_fingerprint,
    )
    db_session.refresh(contribution)
    if damage == "source":
        pins["source_transaction_id"] = str(uuid4())
    elif damage == "mapping":
        pins["mapping_fingerprint"] = "changed"
    elif damage == "value":
        contribution.source_columns = {**representative, "fullname": "Changed"}
    elif damage == "identity":
        from sqlalchemy.orm.attributes import flag_modified

        contribution.identity_values = {"playerid": True}
        flag_modified(contribution, "identity_values")
    elif damage == "transaction":
        contribution.source_transaction_id = None
    elif damage == "tenant":
        contribution.tenant_id = uuid4()
    elif damage == "filter":
        source.identity_filter = {"playerid": 1, "isoffense": 0}
        source.identity_filter_key = _identity_filter_key(source.identity_filter)
    elif damage == "error":
        contribution.error = "incomplete output"
    elif damage == "relationship":
        contribution.relationship_key = "unexpected"
    elif damage == "duplicate":
        from backend.models.tables.tabular_ontology import EntityTabularContribution

        duplicate = EntityTabularContribution(**{**contribution.model_dump(), "id": uuid4()})
        db_session.add(duplicate)
    elif damage == "entity":
        entity.tenant_id = uuid4()
    db_session.add_all([contribution, source, entity])
    db_session.commit()
    db_session.refresh(contribution)
    before = contribution.model_dump()
    with timeline_digest_spool(
        tmp_path / "proof", max_rows=10, max_bytes=1024**2, check_cancel=lambda: None
    ) as spool:
        # Primitive identity_cell encodes the integer as its stable string.
        import json

        from backend.modules.ontology.timeseries.cache_source import identity_key

        identity = json.dumps(identity_key({"playerid": 1}, ["playerid"]), separators=(",", ":"))
        spool.append([(identity, None, 0, b"a" * 32)])
        spool.record_entity_evidence(identity, representative=representative)
        if damage != "unsealed":
            spool.seal()
            spool.record_entity_evidence(identity, shadows={"score": 4})
        kwargs = dict(
            mapping=mapping,
            table=table,
            source_id=source.id,
            pins=pins,
            spool=spool,
            check_cancel=lambda: None,
        )
        if damage:
            with pytest.raises(ValueError):
                read_timeline_binding(db_session, **kwargs)
            assert spool.failed
        else:
            result = read_timeline_binding(db_session, **kwargs)
            assert result["contribution_id"] == contribution.id
            assert result["entity_id"] == entity.id
            assert result["identity_values"] == {"playerid": 1}
            assert result["identity_filter"] == {"playerid": 1, "isoffense": False}
            assert result["payload"][PREPARED_TIME_SERIES_SHADOWS] == {"score": 4}
            assert "run_id" not in result
        assert not db_session.dirty
        assert contribution.model_dump() == before


@pytest.mark.parametrize(
    "damage",
    [
        None,
        "shadow",
        "name",
        "locator",
        "retained_filter",
        "shared_owner",
        "validation",
        "claim",
        "contribution",
        "coverage_extra",
        "coverage_duplicate",
        "coverage_cache",
        "coverage_claim",
        "coverage_source",
        "coverage_other_table_source",
    ],
)
def test_source_entity_values_work_after_checkpoint_reclamation(
    db_session, project, monkeypatch, tmp_path, damage
):
    import json
    from dataclasses import replace

    from sqlalchemy import text
    from sqlmodel import select

    from backend.models.tables.tabular_ontology import EntityTabularContribution
    from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef
    from backend.modules.ontology.tabular_mapping.materialization.recovery_entities import (
        verify_retained_entity_page,
    )
    from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_binding import (
        verify_timeline_entity,
    )
    from backend.modules.ontology.tabular_mapping.materialization.time_series_contract import (
        definition_fingerprint,
    )
    from backend.modules.ontology.timeseries.cache_source import identity_key
    from backend.tests.integration.ontology.test_recovery_entity_values import seed_values

    if damage == "shared_owner":
        from backend.tests.integration.ontology.test_recovery_shared_entity import shared_values

        args, entity, owner, witness = shared_values(db_session, project, monkeypatch)
    else:
        args, entity = seed_values(db_session, project, monkeypatch)
    mapping, table = args["mapping"], args["table"]
    binding = args["page"].rows[0]
    contribution = db_session.get(EntityTabularContribution, binding["contribution_id"])
    source = db_session.exec(
        select(EntityTimeSeriesSourceRef).where(EntityTimeSeriesSourceRef.mapping_id == mapping.id)
    ).one()
    validation = replace(args["validation"], row_filter={"isoffense": False})
    representative = {**contribution.identity_values, "isoffense": False}
    mapping.mapping_config = {
        **mapping.mapping_config,
        "name_column": None,
        "property_mappings": [],
        "row_filter": validation.row_filter,
    }
    contribution.source_columns = representative
    from backend.modules.ontology.projection.contract import (
        generated_entity_projection_column_values,
    )

    projection = generated_entity_projection_column_values(
        args["projection_envelope"], properties=["_tabular", "canonical_name"]
    )
    for field, value in projection.items():
        if field not in {"projection_run_id", "source_materialization_id"}:
            setattr(contribution, field, value)
    if damage == "contribution":
        contribution.output_locator = {"properties": ["wrong"]}
    source.identity_filter = representative
    source.identity_filter_key = _identity_filter_key(representative)
    source.definition_fingerprint = definition_fingerprint(
        mapping.mapping_config["time_series_properties"]
    )
    if damage == "shadow":
        entity.properties = {**entity.properties, "score": 4}
    elif damage == "name":
        entity.canonical_name = "Wrong name"
    elif damage == "locator":
        entity.output_locator = {"properties": ["wrong"]}
    from backend.models.knowledge.identity_resolution import (
        EntityIdentifierClaim,
        IdentityNamespace,
    )
    from backend.modules.ontology.tabular_mapping.identifiers.claims import (
        add_source_defined_identifier_claims_for_row,
        compile_tabular_identifier_claim_specs,
    )

    namespace = IdentityNamespace(
        tenant_id=project.tenant_id, name="current_binding_id", display_name="Current binding"
    )
    mapping.mapping_config = {
        **mapping.mapping_config,
        "entity_type": "person",
        "identity_resolution": {
            "identifier_claims": [
                {
                    "namespace": namespace.name,
                    "column": validation.identity_columns[0],
                    "confidence": 1.0,
                }
            ]
        },
    }
    db_session.add(namespace)
    db_session.flush()
    claim_values = []
    add_source_defined_identifier_claims_for_row(
        db_session,
        specs=compile_tabular_identifier_claim_specs(mapping.mapping_config),
        namespaces={namespace.name: namespace},
        row=representative,
        entity=entity,
        contribution={
            "id": contribution.id,
            "mapping_id": mapping.id,
            "row_key": contribution.row_key,
            "identity_values": contribution.identity_values,
            "source_transaction_id": table.live_transaction_id,
        },
        projection_envelope=args["projection_envelope"],
        pending_values=claim_values,
    )
    claim = EntityIdentifierClaim(**{**claim_values[0], "projection_run_id": None})
    if damage == "claim":
        claim.normalized_value = "wrong"
    db_session.add(claim)
    db_session.add_all([mapping, contribution, source, entity])
    for table_name in (
        "tabular_materialization_prepared_rows",
        "tabular_materialization_run_entities",
    ):
        db_session.execute(
            text(f"DELETE FROM {table_name} WHERE run_id=:run"), {"run": binding["run_id"]}
        )
    db_session.commit()
    pins = dict(
        source_transaction_id=str(table.live_transaction_id),
        mapping_fingerprint=mapping_content_fingerprint(mapping),
        schema_fingerprint=mapping.schema_fingerprint,
    )
    query = text("SELECT to_jsonb(e), ctid::text FROM entities e WHERE id=:id")
    before = db_session.execute(query, {"id": entity.id}).one()
    if damage == "retained_filter":
        with pytest.raises(ValueError, match="retained mapping"):
            verify_retained_entity_page(db_session, **{**args, "validation": validation})
        return
    identity = json.dumps(
        identity_key(representative, sorted(validation.identity_columns)), separators=(",", ":")
    )
    with timeline_digest_spool(
        tmp_path / "proof", max_rows=10, max_bytes=1024**2, check_cancel=lambda: None
    ) as spool:
        spool.append([(identity, None, 0, b"a" * 32)])
        spool.record_entity_evidence(identity, representative=representative)
        spool.seal()
        spool.record_entity_evidence(identity, shadows={"score": 3})
        kwargs = dict(
            mapping=mapping,
            table=table,
            source_id=source.id,
            pins=pins,
            spool=spool,
            validation=validation,
            projection_envelope=args["projection_envelope"],
            check_cancel=lambda: None,
        )
        if damage == "validation":
            kwargs["validation"] = replace(validation, row_filter={})
        if damage and damage != "shared_owner" and not damage.startswith("coverage_"):
            with pytest.raises(
                ValueError,
                match="validation differs|values differ|claims differ|projection differs",
            ):
                verify_timeline_entity(db_session, **kwargs)
            assert spool.failed
        else:
            result = verify_timeline_entity(db_session, **kwargs)
            assert result["entity_id"] == entity.id
            if damage == "shared_owner":
                assert result["shared_owner"] == {
                    "mapping_id": owner.id,
                    "contribution_id": witness.id,
                }
            assert len(result["claim_revisions"]) == 1
            from backend.modules.ontology.tabular_mapping.materialization import (
                recovery_timeline_coverage as coverage,
            )

            if damage != "coverage_cache":
                spool.compare(identity, [(None, b"a" * 32)])
            if damage == "coverage_extra":
                db_session.refresh(contribution)
                db_session.add(
                    EntityTabularContribution(
                        **{**contribution.model_dump(), "id": uuid4(), "row_key": "unexpected-row"}
                    )
                )
                db_session.flush()
            elif damage in {"coverage_source", "coverage_other_table_source"}:
                db_session.refresh(source)
                extra_filter = {**source.identity_filter, "playerid": 2}
                extra_table_id = source.datatable_id
                if damage == "coverage_other_table_source":
                    other_table = DataTable(
                        display_name="Other source",
                        pg_table_name=f"other_{uuid4().hex}",
                        project_id=project.id,
                        tenant_id=project.tenant_id,
                    )
                    db_session.add(other_table)
                    db_session.flush()
                    extra_table_id = other_table.id
                db_session.add(
                    EntityTimeSeriesSourceRef(
                        **{
                            **source.model_dump(),
                            "id": uuid4(),
                            "datatable_id": extra_table_id,
                            "identity_filter": extra_filter,
                            "identity_filter_key": _identity_filter_key(extra_filter),
                        }
                    )
                )
                db_session.flush()
            elif damage == "coverage_claim":
                db_session.refresh(claim)
                db_session.add(EntityIdentifierClaim(**{**claim.model_dump(), "id": uuid4()}))
                db_session.flush()
            coverage_args = dict(
                mapping=mapping,
                table=table,
                pins=pins,
                bindings=[result, result] if damage == "coverage_duplicate" else [result],
                spool=spool,
                check_cancel=lambda: None,
            )
            if damage and damage != "shared_owner":
                with pytest.raises(ValueError, match="coverage|cover"):
                    coverage.verify_timeline_coverage(db_session, **coverage_args)
                assert spool.failed
            else:
                assert coverage.verify_timeline_coverage(db_session, **coverage_args) == dict(
                    entities=1, sources=1, claims=1, relationships=0, observations=1
                )
        db_session.commit()
        assert db_session.execute(query, {"id": entity.id}).one() == before
