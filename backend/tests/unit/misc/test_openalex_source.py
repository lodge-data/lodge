"""Tests for the OpenAlex connector source."""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlmodel import Session, select

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.connectors.sources import SourceRegistry, SyncMode
from backend.core.connectors.sources.openalex import OpenAlexConfigError, OpenAlexSource
from backend.models.connectors.configs import ConnectorConfig
from backend.models.tables.data_tables import DataTable
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.network_mappings import NetworkMapping

pytestmark = pytest.mark.unit


def _sample_work(work_id: str = "W1") -> dict:
    return {
        "id": f"https://openalex.org/{work_id}",
        "doi": "https://doi.org/10.1234/example",
        "display_name": "Governing Artificial Intelligence in Public Institutions",
        "publication_year": 2024,
        "publication_date": "2024-02-03",
        "type": "article",
        "cited_by_count": 42,
        "open_access": {"is_oa": True, "oa_status": "gold"},
        "primary_location": {"source": {"display_name": "Policy Research Journal"}},
        "primary_topic": {"display_name": "Artificial intelligence governance"},
        "topics": [
            {"display_name": "Artificial intelligence governance"},
            {"display_name": "Public policy"},
        ],
        "abstract_inverted_index": {
            "This": [0],
            "paper": [1],
            "studies": [2],
            "governance": [3],
        },
        "referenced_works": ["https://openalex.org/W9"],
        "updated_date": "2026-01-01T00:00:00Z",
        "authorships": [
            {
                "author_position": "first",
                "is_corresponding": True,
                "author": {
                    "id": "https://openalex.org/A1",
                    "display_name": "Ada Researcher",
                    "orcid": "https://orcid.org/0000-0000-0000-0001",
                    "works_count": 12,
                    "cited_by_count": 100,
                },
                "institutions": [
                    {
                        "id": "https://openalex.org/I1",
                        "display_name": "Example University",
                        "country_code": "US",
                        "type": "education",
                        "ror": "https://ror.org/123",
                    }
                ],
            },
            {
                "author_position": "last",
                "author": {
                    "id": "https://openalex.org/A2",
                    "display_name": "Ben Analyst",
                    "works_count": 5,
                    "cited_by_count": 20,
                },
                "institutions": [
                    {
                        "id": "https://openalex.org/I2",
                        "display_name": "Policy Lab",
                        "country_code": "GB",
                        "type": "nonprofit",
                    }
                ],
            },
        ],
    }


def _connector(
    db_session: Session,
    project,
    *,
    display_name: str = "OpenAlex Demo",
) -> ConnectorConfig:
    connector = ConnectorConfig(
        id=uuid.uuid4(),
        project_id=project.id,
        connector_type="openalex",
        display_name=display_name,
        credentials_encrypted=encrypt_credentials({}),
        status="active",
        config_json={
            "query": "artificial intelligence governance",
            "from_year": 2020,
            "to_year": 2026,
            "max_works": 1,
            "create_tables": True,
        },
    )
    db_session.add(connector)
    db_session.commit()
    db_session.refresh(connector)
    return connector


class TestOpenAlexSource:
    def test_registered(self):
        assert SourceRegistry.get("openalex") is OpenAlexSource

    def test_invalid_year_range_raises(self):
        with pytest.raises(OpenAlexConfigError, match="from_year"):
            OpenAlexSource({}, {"query": "x", "from_year": 2026, "to_year": 2020})

    def test_non_integer_limit_raises_config_error(self):
        with pytest.raises(OpenAlexConfigError, match="max_works"):
            OpenAlexSource({}, {"query": "x", "max_works": "many"})

    def test_table_mode_suppresses_document_ingestion(self):
        default_source = OpenAlexSource(
            {},
            {
                "query": "artificial intelligence governance",
                "max_works": 1,
            },
        )
        table_source = OpenAlexSource(
            {},
            {
                "query": "artificial intelligence governance",
                "max_works": 1,
                "create_tables": True,
            },
        )
        document_source = OpenAlexSource(
            {},
            {
                "query": "artificial intelligence governance",
                "max_works": 1,
                "create_tables": False,
            },
        )

        assert default_source.streams()[0].emit_documents is False
        assert table_source.streams()[0].emit_documents is False
        assert document_source.streams()[0].emit_documents is True
        assert OpenAlexSource.preview_output_kinds({"create_tables": True}) == ("tables",)
        assert OpenAlexSource.preview_output_kinds({"create_tables": False}) == ("documents",)

    @pytest.mark.asyncio
    async def test_stream_reads_works_and_builds_readable_document(self, mock_httpx):
        mock_httpx.get("https://api.openalex.org/works").mock(
            return_value=httpx.Response(
                200,
                json={"meta": {"next_cursor": None}, "results": [_sample_work()]},
            )
        )
        source = OpenAlexSource(
            {},
            {
                "query": "artificial intelligence governance",
                "from_year": 2020,
                "to_year": 2026,
                "max_works": 1,
            },
        )
        stream = source.streams()[0]

        records = [
            record async for record in stream.read_records(SyncMode.INCREMENTAL, stream_state={})
        ]

        assert len(records) == 1
        data = records[0].data
        assert data["work_id"] == "W1"
        assert data["_lodge_document_title"] == (
            "Governing Artificial Intelligence in Public Institutions"
        )
        assert "This paper studies governance" in data["_lodge_document_text"]

    @pytest.mark.asyncio
    async def test_preview_lists_exact_openalex_works(
        self, session_factory, project, db_session: Session, mock_httpx
    ):
        mock_httpx.get("https://api.openalex.org/works").mock(
            return_value=httpx.Response(
                200,
                json={"meta": {"next_cursor": None}, "results": [_sample_work()]},
            )
        )
        connector = _connector(db_session, project)
        source = OpenAlexSource({}, connector.config_json)

        preview = await source.preview_sync(
            session_factory=session_factory,
            connector=connector,
            streams=source.streams(),
        )

        assert preview["status"] == "openalex_preview"
        assert preview["query"]["query"] == "artificial intelligence governance"
        assert preview["totals"]["records_found"] == 1
        assert preview["totals"]["records_to_process"] == 1
        assert preview["totals"]["authors"] == 2
        assert preview["totals"]["institutions"] == 2
        assert preview["totals"]["coauthorship_edges"] == 1
        assert preview["records"] == [
            {
                "id": "W1",
                "title": "Governing Artificial Intelligence in Public Institutions",
                "state": "new",
                "publication_year": 2024,
                "publication_date": "2024-02-03",
                "cited_by_count": 42,
                "source_name": "Policy Research Journal",
                "type": "article",
                "doi": "https://doi.org/10.1234/example",
                "authors": "Ada Researcher; Ben Analyst",
                "institutions": "Example University; Policy Lab",
                "author_count": 2,
                "institution_count": 2,
                "primary_topic": "Artificial intelligence governance",
                "updated_date": "2026-01-01T00:00:00Z",
            }
        ]
        assert preview["materializations"] == [
            {"kind": "table", "name": "OpenAlex Works"},
            {"kind": "table", "name": "OpenAlex Authors"},
            {"kind": "table", "name": "OpenAlex Institutions"},
            {"kind": "table", "name": "OpenAlex Authorships"},
            {"kind": "table", "name": "OpenAlex Coauthorship Edges"},
            {"kind": "network", "name": "OpenAlex Coauthorship Network"},
        ]

    @pytest.mark.asyncio
    async def test_preview_lists_documents_when_table_creation_is_disabled(
        self, session_factory, project, db_session: Session, mock_httpx
    ):
        mock_httpx.get("https://api.openalex.org/works").mock(
            return_value=httpx.Response(
                200,
                json={"meta": {"next_cursor": None}, "results": [_sample_work()]},
            )
        )
        connector = _connector(db_session, project)
        connector.config_json = {**connector.config_json, "create_tables": False}
        db_session.add(connector)
        db_session.commit()
        source = OpenAlexSource({}, connector.config_json)

        preview = await source.preview_sync(
            session_factory=session_factory,
            connector=connector,
            streams=source.streams(),
        )

        assert preview["materializations"] == [
            {"kind": "document", "name": "OpenAlex work documents"}
        ]
        assert preview["totals"]["tables_to_create"] == 0
        assert preview["totals"]["networks_to_create"] == 0

    @pytest.mark.asyncio
    async def test_finalize_creates_tables_mapping_and_workspace(
        self, db_session: Session, session_factory, project, mock_httpx
    ):
        mock_httpx.get("https://api.openalex.org/works").mock(
            return_value=httpx.Response(
                200,
                json={"meta": {"next_cursor": None}, "results": [_sample_work()]},
            )
        )
        connector = _connector(db_session, project)
        source = OpenAlexSource({}, connector.config_json)
        stream = source.streams()[0]
        _ = [record async for record in stream.read_records(SyncMode.INCREMENTAL, stream_state={})]

        details = source.finalize_sync(
            session_factory=session_factory,
            connector=connector,
            processed_document_ids=[],
        )

        tables = db_session.exec(
            select(DataTable).where(DataTable.connector_config_id == connector.id)
        ).all()
        scoped = str(connector.id)[:8]
        table_names = {table.display_name for table in tables}
        assert {
            f"OpenAlex Demo Works ({scoped})",
            f"OpenAlex Demo Authors ({scoped})",
            f"OpenAlex Demo Institutions ({scoped})",
            f"OpenAlex Demo Authorships ({scoped})",
            f"OpenAlex Demo Coauthorship Edges ({scoped})",
        } <= table_names
        mapping = db_session.exec(
            select(NetworkMapping).where(
                NetworkMapping.display_name == f"OpenAlex Demo Coauthorship Network ({scoped})"
            )
        ).one()
        workspace = db_session.exec(
            select(NetworkWorkspace).where(NetworkWorkspace.mapping_id == mapping.id)
        ).one()
        assert mapping.node_label_col == "display_name"
        assert mapping.edge_source_col == "source_author_id"
        assert mapping.size_by_col == "works_in_subset"
        assert workspace.source_type == "mapping"
        assert details["openalex"]["works_ingested"] == 1
        assert details["openalex"]["network_mapping_id"] == str(mapping.id)

    @pytest.mark.asyncio
    async def test_finalize_refreshes_previous_tables_for_same_connector(
        self, db_session: Session, session_factory, project, mock_httpx
    ):
        mock_httpx.get("https://api.openalex.org/works").mock(
            return_value=httpx.Response(
                200,
                json={"meta": {"next_cursor": None}, "results": [_sample_work()]},
            )
        )
        connector = _connector(db_session, project)
        scoped = str(connector.id)[:8]

        snapshots: list[dict[str, uuid.UUID]] = []
        mapping_ids: list[uuid.UUID] = []
        workspace_ids: list[uuid.UUID] = []
        for _ in range(2):
            source = OpenAlexSource({}, connector.config_json)
            stream = source.streams()[0]
            _ = [
                record
                async for record in stream.read_records(SyncMode.INCREMENTAL, stream_state={})
            ]
            source.finalize_sync(
                session_factory=session_factory,
                connector=connector,
                processed_document_ids=[],
            )
            tables = db_session.exec(
                select(DataTable).where(DataTable.connector_config_id == connector.id)
            ).all()
            snapshots.append(
                {table.source_path or table.display_name: table.id for table in tables}
            )
            mapping = db_session.exec(
                select(NetworkMapping).where(
                    NetworkMapping.display_name == f"OpenAlex Demo Coauthorship Network ({scoped})"
                )
            ).one()
            workspace = db_session.exec(
                select(NetworkWorkspace).where(NetworkWorkspace.mapping_id == mapping.id)
            ).one()
            mapping_ids.append(mapping.id)
            workspace_ids.append(workspace.id)

        tables = db_session.exec(
            select(DataTable).where(DataTable.connector_config_id == connector.id)
        ).all()
        assert len(tables) == 5
        assert len({table.pg_table_name for table in tables}) == 5
        assert snapshots[0] == snapshots[1]
        assert mapping_ids[0] == mapping_ids[1]
        assert workspace_ids[0] == workspace_ids[1]

    @pytest.mark.asyncio
    async def test_finalize_allows_multiple_openalex_slices_in_one_project(
        self, db_session: Session, session_factory, project, mock_httpx
    ):
        mock_httpx.get("https://api.openalex.org/works").mock(
            return_value=httpx.Response(
                200,
                json={"meta": {"next_cursor": None}, "results": [_sample_work()]},
            )
        )
        connectors = [
            _connector(db_session, project, display_name="OpenAlex Slice A"),
            _connector(db_session, project, display_name="OpenAlex Slice B"),
        ]

        for connector in connectors:
            source = OpenAlexSource({}, connector.config_json)
            stream = source.streams()[0]
            _ = [
                record
                async for record in stream.read_records(SyncMode.INCREMENTAL, stream_state={})
            ]
            source.finalize_sync(
                session_factory=session_factory,
                connector=connector,
                processed_document_ids=[],
            )

        tables = db_session.exec(select(DataTable).where(DataTable.project_id == project.id)).all()
        openalex_tables = [
            table
            for table in tables
            if table.connector_config_id in {connector.id for connector in connectors}
        ]
        assert len(openalex_tables) == 10
        assert len({table.pg_table_name for table in openalex_tables}) == 10
        assert len({table.display_name for table in openalex_tables}) == 10

        mappings = db_session.exec(
            select(NetworkMapping).where(NetworkMapping.project_id == project.id)
        ).all()
        mapping_names = {mapping.display_name for mapping in mappings}
        assert {
            f"{connector.display_name} Coauthorship Network ({str(connector.id)[:8]})"
            for connector in connectors
        } <= mapping_names
