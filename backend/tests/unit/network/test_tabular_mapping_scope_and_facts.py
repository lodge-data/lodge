"""Two ways the tabular mapping path failed an operator who did nothing wrong.

A branch working copy is a *new row with a new id*, so an id discovered from
one scope is not a key in the other -- and the agent control rejected such an
id with a message claiming the table was not in the project at all.

Separately, a mapping declaring no properties, no relationships, and no fact
lifts validated and activated, producing entities that carry an identity and a
name while discarding every other column. Nothing downstream could tell that
apart from a table that had nothing else to say.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.agent.ontology_workspace.tabular_controls import _table_or_error
from backend.core.ontology.branch_scope import project_branch_scope as branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidationError,
    schema_fingerprint,
)
from backend.modules.ontology.tabular_mapping.validation.core import (
    validate_tabular_ontology_mapping,
)

pytestmark = pytest.mark.integration


def _table(db_session: Session, project: Project, name: str, columns: list[str]) -> DataTable:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"data_{uuid.uuid4().hex[:16]}",
        columns=[{"name": column, "type": "TEXT"} for column in columns],
        row_count=3,
        source_filename=f"{name}.csv",
    )
    db_session.add(table)
    db_session.commit()
    db_session.refresh(table)
    return table


def _branch(db_session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Mapping branch",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    return branch


class TestDatatableIdResolution:
    def test_a_main_table_resolves_from_inside_a_branch(
        self, db_session: Session, project: Project
    ) -> None:
        """The everyday case: no working copy exists yet, so the id search
        returned is the Main row's and must keep working inside a branch."""
        table = _table(db_session, project, "KenPom 2026", ["team", "adj_em"])
        branch = _branch(db_session, project)

        with branch_scope(branch.id):
            resolved = _table_or_error(db_session, project, str(table.id))

        assert resolved.id == table.id

    def test_an_unknown_id_still_says_it_is_not_in_this_project(
        self, db_session: Session, project: Project
    ) -> None:
        with pytest.raises(ValueError, match="does not reference a table in this project"):
            _table_or_error(db_session, project, str(uuid.uuid4()))

    def test_a_malformed_id_is_reported_as_malformed(
        self, db_session: Session, project: Project
    ) -> None:
        with pytest.raises(ValueError, match="datatable_id"):
            _table_or_error(db_session, project, "not-a-uuid")

    def test_another_branch_copy_is_named_as_such(
        self, db_session: Session, project: Project
    ) -> None:
        """The id exists and is in this project, but belongs to a branch that
        is not checked out. Saying "not in this project" would be false, and
        is what sent the operator looking for a bad id."""
        other = _branch(db_session, project)
        # Created from inside that branch: the write guard refuses to stamp a
        # branch onto a row from another scope, which is the rule this test
        # depends on rather than works around.
        with branch_scope(other.id):
            table = _table(db_session, project, "Branch-owned table", ["team"])
        assert table.project_branch_id == other.id

        with pytest.raises(ValueError, match="owned by another project branch"):
            _table_or_error(db_session, project, str(table.id))


class TestMappingMustCarryFacts:
    def _entity_type(self, db_session: Session, project: Project, name: str) -> None:
        db_session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name.title(),
                properties=[],
            )
        )
        db_session.commit()

    def _config(self, table: DataTable, **overrides) -> dict:
        config = {
            "entity_type": "team",
            "display_name": "Team",
            "aggregation": "row_per_entity",
            "identity_columns": ["team"],
            "name_column": "team",
            "property_mappings": [],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(table),
        }
        config.update(overrides)
        return config

    def test_a_mapping_that_would_discard_every_stat_is_refused(
        self, db_session: Session, project: Project
    ) -> None:
        """The KenPom shape: identity and name mapped, every fact column
        dropped, and the platform reporting success."""
        self._entity_type(db_session, project, "team")
        table = _table(
            db_session, project, "KenPom 2026", ["team", "adj_em", "adj_o", "adj_d"]
        )

        with pytest.raises(MappingValidationError) as caught:
            validate_tabular_ontology_mapping(
                db_session,
                datatable=table,
                tenant_id=project.tenant_id,
                mapping_config=self._config(table),
            )

        message = str(caught.value)
        assert "records no facts" in message
        # Names what would be lost, so the fix does not require guessing.
        assert "adj_em" in message and "adj_o" in message and "adj_d" in message

    def test_a_genuine_roster_still_validates(
        self, db_session: Session, project: Project
    ) -> None:
        """Every column is consumed by identity and name, so nothing is being
        discarded and there is nothing to warn about."""
        self._entity_type(db_session, project, "team")
        table = _table(db_session, project, "Teams", ["team"])

        validation = validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=self._config(table),
        )

        assert validation.entity_type == "team"

    def test_one_mapped_property_is_enough(
        self, db_session: Session, project: Project
    ) -> None:
        """The guard is about recording nothing at all, not about coverage."""
        self._entity_type(db_session, project, "team")
        table = _table(db_session, project, "KenPom 2026", ["team", "adj_em", "adj_o"])

        validation = validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=self._config(
                table,
                property_mappings=[{"property": "adj_em", "column": "adj_em"}],
            ),
        )

        assert len(validation.property_mappings) == 1

    def test_discarding_can_be_declared_intentional(
        self, db_session: Session, project: Project
    ) -> None:
        """A parser artifact column should not force an author to invent a
        property for it, so intent can be stated instead."""
        self._entity_type(db_session, project, "team")
        table = _table(db_session, project, "Teams", ["team", "unnamed_0"])

        validation = validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=self._config(table, allow_no_property_mappings=True),
        )

        assert validation.property_mappings == []
