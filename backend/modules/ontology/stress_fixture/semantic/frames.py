"""DataFrame builders for semantic ontology stress fixtures."""

from __future__ import annotations

import pandas as pd


def author_rows_dataframe(row_count: int) -> pd.DataFrame:
    indexes = _one_based_index(row_count)
    return pd.DataFrame(
        {
            "orcid": indexes.map(stress_orcid),
            "display_name": indexes.map(lambda index: f"Semantic Researcher {index:08d}"),
            "author_group": indexes,
        }
    )


def publication_rows_dataframe(row_count: int) -> pd.DataFrame:
    indexes = _one_based_index(row_count)
    return pd.DataFrame(
        {
            "doi": indexes.map(lambda index: f"10.7300/lodge-stress.{index}"),
            "title": indexes.map(lambda index: f"Semantic Stress Publication {index:08d}"),
            "publication_group": indexes,
        }
    )


def fact_rows_dataframe(
    *,
    fact_rows: int,
    author_rows: int,
    publication_rows: int,
) -> pd.DataFrame:
    indexes = _one_based_index(fact_rows)
    zero_based = indexes - 1
    author_indexes = (zero_based % author_rows) + 1
    publication_indexes = (zero_based % publication_rows) + 1
    return pd.DataFrame(
        {
            "fact_key": indexes.map(lambda index: f"semantic-fact-{index}"),
            "author_orcid": author_indexes.map(stress_orcid),
            "publication_doi": publication_indexes.map(
                lambda index: f"10.7300/lodge-stress.{index}"
            ),
            "work_title": indexes.map(lambda index: f"Semantic Stress Authorship {index:08d}"),
            "publication_year": 2000 + (zero_based % 25),
            "evidence_weight": 1.0 + (zero_based % 5) / 10,
            "source_url": indexes.map(
                lambda index: f"https://example.invalid/stress/semantic/{index}"
            ),
        }
    )


def stress_orcid(index_value: int) -> str:
    return (
        f"{(index_value // 1_000_000_000_000) % 10_000:04d}-"
        f"{(index_value // 100_000_000) % 10_000:04d}-"
        f"{(index_value // 10_000) % 10_000:04d}-"
        f"{index_value % 10_000:04d}"
    )


def _one_based_index(row_count: int) -> pd.RangeIndex:
    if row_count < 1:
        raise ValueError("semantic stress DataFrame row_count must be at least 1")
    return pd.RangeIndex(start=1, stop=row_count + 1, step=1)
