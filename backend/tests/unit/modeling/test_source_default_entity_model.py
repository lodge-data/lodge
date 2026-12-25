"""Pin per-Source DEFAULT_ENTITY_MODEL declarations.

Each connector class declares the ontology shape its tables most
naturally fit. Time-series fact tables (CoinGecko market_chart,
Yahoo Finance OHLC, Coinbase ticks) declare ``time_series`` so the
proposer doesn't have to reverse-engineer the shape from the schema.
Natural-entity tables (arXiv papers, OpenAlex works) declare
``row_per_entity``. Ambiguous sources (Postgres, S3, OneDrive,
Google Drive, Gmail, Notion, Airtable, HttpJson) leave it ``None``
to force the operator's choice at proposal time.

Why test the ClassVar values: a connector's data shape is a contract
the proposer leans on. Silently flipping CoinGecko from
``time_series`` to ``row_per_entity`` would explode the entity table
the next time someone approves a default mapping. Pinning the values
in tests makes those flips visible in code review.
"""

from __future__ import annotations

import pytest

from backend.core.connectors.sources.airtable import AirtableSource
from backend.core.connectors.sources.arxiv import ArxivSource
from backend.core.connectors.sources.azure_blob import AzureBlobSource
from backend.core.connectors.sources.base import Source
from backend.core.connectors.sources.coinbase_market_data import CoinbaseMarketDataSource
from backend.core.connectors.sources.coingecko import CoinGeckoSource
from backend.core.connectors.sources.gmail import GmailSource
from backend.core.connectors.sources.google_drive import GoogleDriveSource
from backend.core.connectors.sources.http_json import HttpJsonSource
from backend.core.connectors.sources.notion import NotionSource
from backend.core.connectors.sources.onedrive import OneDriveSource
from backend.core.connectors.sources.openalex import OpenAlexSource
from backend.core.connectors.sources.postgres import PostgresSource
from backend.core.connectors.sources.s3 import S3Source
from backend.core.connectors.sources.yahoo_finance import YahooFinanceSource

pytestmark = pytest.mark.unit


def test_base_source_default_is_none() -> None:
    """The base default is ``None`` -- 'ambiguous, force the operator
    to choose.' A subclass that forgets to declare gets the safe
    behaviour by default."""
    assert Source.DEFAULT_ENTITY_MODEL is None


def test_time_series_sources_declare_time_series() -> None:
    """All three known time-series sources must declare time_series.
    A typo here would cause the proposer to suggest a row-per-entity
    mapping over a fact table -- tens of millions of entities for one
    binding."""
    assert CoinGeckoSource.DEFAULT_ENTITY_MODEL == "time_series"
    assert YahooFinanceSource.DEFAULT_ENTITY_MODEL == "time_series"
    assert CoinbaseMarketDataSource.DEFAULT_ENTITY_MODEL == "time_series"


def test_natural_entity_sources_declare_row_per_entity() -> None:
    """Sources where each row is one canonical real-world thing
    (papers, works, authors) declare ``row_per_entity`` so the
    proposer doesn't try to dedupe to one entity per identity --
    a stable arXiv paper id should produce one paper-entity, not
    a 'latest snapshot.'"""
    assert ArxivSource.DEFAULT_ENTITY_MODEL == "row_per_entity"
    assert OpenAlexSource.DEFAULT_ENTITY_MODEL == "row_per_entity"


def test_ambiguous_sources_inherit_none() -> None:
    """Sources whose tables vary by config (operator-supplied SQL,
    arbitrary S3 prefixes, free-form HTTP) leave the model as None so
    the proposer surfaces the choice at proposal time. Hard-coding a
    default for these would be wrong about half the time."""
    for cls in (
        PostgresSource,
        S3Source,
        AzureBlobSource,
        OneDriveSource,
        GoogleDriveSource,
        GmailSource,
        NotionSource,
        AirtableSource,
        HttpJsonSource,
    ):
        assert cls.DEFAULT_ENTITY_MODEL is None, f"{cls.__name__} should be ambiguous"
