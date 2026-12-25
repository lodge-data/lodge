"""A mapping whose rows attach to another mapping's records contributes its facts.

The staff table owns each staff record. A directory table attaches to the same
records through a unique email identifier. The directory's own properties show
on the records, the owner's properties and name stay the owner's, and the
directory's properties leave when its rows or the mapping itself go away.
"""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.core.ontology.purge.mapping import purge_tabular_mapping_outputs
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.identity_resolution import IdentityNamespace
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403

_STAFF_ROWS = [
    {"email": "ada@example.com", "name": "Ada Staff", "title": "Coach"},
    {"email": "bo@example.com", "name": "Bo Staff", "title": "Scout"},
]
_DIRECTORY_ROWS = [
    {
        "email": "ada@example.com",
        "full_name": "Ada Directory",
        "title": "Directory title",
        "given_name": "Ada",
    },
    {
        "email": "bo@example.com",
        "full_name": "Bo Directory",
        "title": "Directory title",
        "given_name": "Bo",
    },
]


def _claim_config(namespace: str) -> dict[str, Any]:
    return {
        "identifier_claims": [
            {"namespace": namespace, "column": "email", "role": "entity_unique", "confidence": 1}
        ]
    }


def _staff_and_directory(
    session: Session, project: Project
) -> tuple[DataTable, TabularOntologyMapping, DataTable, TabularOntologyMapping]:
    _seed_ontology(
        session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["staff_member"]
    )
    session.add(
        IdentityNamespace(tenant_id=project.tenant_id, name="staff_email", display_name="Email")
    )
    session.commit()
    staff_table = _datatable(
        session, project, name="Staff", columns=_columns("email", "name", "title")
    )
    staff = _mapping(
        session,
        staff_table,
        entity_type="staff_member",
        identity_columns=["email"],
        name_column="name",
        property_mappings=[
            {"column": "email", "property": "email", "type": "string"},
            {"column": "title", "property": "title", "type": "string"},
        ],
    )
    staff.mapping_config = {
        **staff.mapping_config,
        "identity_resolution": _claim_config("staff_email"),
    }
    directory_table = _datatable(
        session,
        project,
        name="Directory",
        columns=_columns("email", "full_name", "title", "given_name"),
    )
    directory = _mapping(
        session,
        directory_table,
        entity_type="staff_member",
        identity_columns=["email"],
        name_column="full_name",
        property_mappings=[
            {"column": "title", "property": "title", "type": "string"},
            {"column": "given_name", "property": "given_name", "type": "string"},
        ],
    )
    directory.mapping_config = {
        **directory.mapping_config,
        "identity_resolution": _claim_config("staff_email"),
    }
    session.add_all([staff, directory])
    session.commit()
    return staff_table, staff, directory_table, directory


def _run(session: Session, project: Project, mapping: TabularOntologyMapping, table: DataTable):
    run = materialize_tabular_ontology_mapping(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert run.status == "completed", run.failures
    return run


def _staff_by_email(session: Session, project: Project) -> dict[str, Entity]:
    session.expire_all()
    return {
        str((entity.properties or {}).get("email")): entity
        for entity in _entities(session, project)
        if entity.entity_type == "staff_member" and entity.archived_at is None
    }


def _materialize_both(
    session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    *,
    directory_rows: list[dict[str, Any]] = _DIRECTORY_ROWS,
) -> tuple[DataTable, TabularOntologyMapping, DataTable, TabularOntologyMapping]:
    staff_table, staff, directory_table, directory = _staff_and_directory(session, project)
    _patch_rows(monkeypatch, {staff_table.id: _STAFF_ROWS, directory_table.id: directory_rows})
    _run(session, project, staff, staff_table)
    _run(session, project, directory, directory_table)
    return staff_table, staff, directory_table, directory


def test_attached_rows_add_their_properties_to_the_owned_records(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _staff_table, staff, _directory_table, _directory = _materialize_both(
        db_session, project, monkeypatch
    )

    records = _staff_by_email(db_session, project)
    assert sorted(records) == ["ada@example.com", "bo@example.com"]
    ada = records["ada@example.com"]
    assert (ada.properties or {})["given_name"] == "Ada"
    # The owner's keys, name and source metadata stay the owner's.
    assert (ada.properties or {})["title"] == "Coach"
    assert ada.canonical_name == "Ada Staff"
    assert ada.source_mapping_id == staff.id
    assert (ada.properties or {})["_tabular"]["mapping_id"] == str(staff.id)


def test_rerunning_either_mapping_keeps_and_refreshes_attached_values(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    staff_table, staff, directory_table, directory = _materialize_both(
        db_session, project, monkeypatch
    )
    renamed = [{**_DIRECTORY_ROWS[0], "given_name": "Adaline"}, _DIRECTORY_ROWS[1]]
    _patch_rows(monkeypatch, {staff_table.id: _STAFF_ROWS, directory_table.id: renamed})

    _run(db_session, project, directory, directory_table)
    assert (_staff_by_email(db_session, project)["ada@example.com"].properties or {})[
        "given_name"
    ] == "Adaline"

    # The owner's rerun purges keys nobody declares, never the directory's.
    _run(db_session, project, staff, staff_table)
    ada = _staff_by_email(db_session, project)["ada@example.com"]
    assert (ada.properties or {})["given_name"] == "Adaline"
    assert (ada.properties or {})["title"] == "Coach"


def test_a_human_override_beats_the_attached_value(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _staff_table, _staff, directory_table, directory = _materialize_both(
        db_session, project, monkeypatch
    )
    ada = _staff_by_email(db_session, project)["ada@example.com"]
    profile = db_session.scalars(
        select(EntityProfile).where(col(EntityProfile.entity_id) == ada.id)
    ).one_or_none() or EntityProfile(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=ada.id,
        display_name=ada.canonical_name,
        source_fingerprint=uuid.uuid4().hex,
    )
    profile.user_overrides = {"properties": {"given_name": "Ada (preferred)"}}
    db_session.add(profile)
    db_session.commit()

    _run(db_session, project, directory, directory_table)

    ada = _staff_by_email(db_session, project)["ada@example.com"]
    assert (ada.properties or {})["given_name"] == "Ada (preferred)"


def test_a_dropped_attached_column_leaves_the_records(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _staff_table, _staff, directory_table, directory = _materialize_both(
        db_session, project, monkeypatch
    )
    directory.mapping_config = {
        **directory.mapping_config,
        "property_mappings": [{"column": "title", "property": "title", "type": "string"}],
    }
    db_session.add(directory)
    db_session.commit()

    _run(db_session, project, directory, directory_table)

    ada = _staff_by_email(db_session, project)["ada@example.com"]
    assert "given_name" not in (ada.properties or {})
    assert (ada.properties or {})["title"] == "Coach"


def test_a_removed_attached_row_takes_its_properties_with_it(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    staff_table, _staff, directory_table, directory = _materialize_both(
        db_session, project, monkeypatch
    )
    _patch_rows(monkeypatch, {staff_table.id: _STAFF_ROWS, directory_table.id: _DIRECTORY_ROWS[1:]})

    _run(db_session, project, directory, directory_table)

    records = _staff_by_email(db_session, project)
    # The owner keeps the record alive. Only the directory's facts leave it.
    assert sorted(records) == ["ada@example.com", "bo@example.com"]
    assert "given_name" not in (records["ada@example.com"].properties or {})
    assert (records["ada@example.com"].properties or {})["title"] == "Coach"
    assert (records["bo@example.com"].properties or {})["given_name"] == "Bo"


def test_purging_the_attached_mapping_strips_its_properties_and_their_index(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _staff_table, _staff, _directory_table, directory = _materialize_both(
        db_session, project, monkeypatch
    )
    ada = _staff_by_email(db_session, project)["ada@example.com"]
    directory.status = "retired"
    db_session.add(directory)
    db_session.commit()

    purge_tabular_mapping_outputs(
        db_session,
        mapping=directory,
        tenant_id=project.tenant_id,
        actor_id=None,
        dry_run=False,
    )
    db_session.commit()

    records = _staff_by_email(db_session, project)
    assert sorted(records) == ["ada@example.com", "bo@example.com"]
    for record in records.values():
        assert "given_name" not in (record.properties or {})
        assert (record.properties or {})["title"] in {"Coach", "Scout"}
    indexed = db_session.scalars(
        select(OntologyPropertyValue.property_name).where(
            col(OntologyPropertyValue.entity_id) == ada.id
        )
    ).all()
    assert "given_name" not in indexed
