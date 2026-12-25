"""Blocking for the two-list matcher: which cross-list pairs get scored at all.

Two lists of 5,000 rows are 25 million pairs, nearly all of them obviously
different. Blocking keeps the few worth scoring:

* Every row of each list is embedded with the deployment's hosted embedder
  (the same one the ``embedding_ann`` resolution lane uses), and each row keeps
  its ``TOP_K`` nearest rows in the other list above ``MIN_COSINE``. Both
  directions are kept, so a row that is many rows' neighbour cannot crowd out
  a row whose only neighbour it is.
* Rows whose normalized names are identical are always paired, so an exact
  name never depends on the embedder ranking it. A name shared by more than
  ``EXACT_BLOCK_MAX`` rows on either side ("Starbucks") is left to the
  embedder, which ranks those rows by their addresses.

Identical blocking texts are embedded once.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

import numpy as np

from backend.modules.list_match.normalize import MatchRecord
from backend.modules.ontology.identity_resolution.candidates.embedding_inputs import (
    EmbeddingBatch,
    EmbedTexts,
)

#: Nearest rows in the other list each row keeps.
TOP_K = 5
#: Cosine similarity below which a neighbour is not worth scoring. Short
#: unrelated business records sit near 0.2-0.4 on text-embedding-3-small.
MIN_COSINE = 0.45
#: Largest exact-name block paired in full; bigger blocks go to the embedder.
EXACT_BLOCK_MAX = 20
#: Texts per embedder call. The route's embedder splits each call across eight
#: simultaneous provider requests of at most 1,250 texts (OpenAI accepts 2,048
#: inputs per request, and Gemini's provider sends them 100 at a time), so a
#: full run of 10,000 distinct texts is one call.
EMBED_BATCH = 10_000
#: Rows of the similarity matrix computed at once (bounds peak memory).
_SIMILARITY_CHUNK = 512


def unique_blocking_texts(left: Sequence[MatchRecord], right: Sequence[MatchRecord]) -> list[str]:
    """Every distinct blocking text across both lists, in first-seen order."""
    return list(dict.fromkeys(record.blocking_text() for record in (*left, *right)))


def embed_unique(texts: Sequence[str], embed_texts: EmbedTexts) -> dict[str, np.ndarray]:
    """Unit-length vectors for each text, embedded in batches."""
    vectors: dict[str, np.ndarray] = {}
    for start in range(0, len(texts), EMBED_BATCH):
        batch = list(texts[start : start + EMBED_BATCH])
        result = embed_texts(batch)
        embedded = result.vectors if isinstance(result, EmbeddingBatch) else result
        if len(embedded) != len(batch):
            raise RuntimeError(f"embedder returned {len(embedded)} vectors for {len(batch)} texts")
        for text, vector in zip(batch, embedded):
            array = np.asarray(vector, dtype=np.float32)
            norm = float(np.linalg.norm(array))
            vectors[text] = array / norm if norm > 0 else array
    return vectors


def _matrix(records: Sequence[MatchRecord], vectors: dict[str, np.ndarray]) -> np.ndarray:
    return np.stack([vectors[record.blocking_text()] for record in records])


def _nearest(queries: np.ndarray, targets: np.ndarray, *, k: int) -> list[tuple[int, int]]:
    """(query index, target index) for each query's top ``k`` targets above ``MIN_COSINE``."""
    found: list[tuple[int, int]] = []
    k = min(k, targets.shape[0])
    for start in range(0, queries.shape[0], _SIMILARITY_CHUNK):
        similarity = queries[start : start + _SIMILARITY_CHUNK] @ targets.T
        top = np.argpartition(-similarity, k - 1, axis=1)[:, :k]
        kept = np.take_along_axis(similarity, top, axis=1) >= MIN_COSINE
        rows, columns = np.nonzero(kept)
        found.extend(zip((rows + start).tolist(), top[rows, columns].tolist()))
    return found


def _rows_by_name(records: Sequence[MatchRecord]) -> dict[str, list[int]]:
    rows: dict[str, list[int]] = defaultdict(list)
    for index, record in enumerate(records):
        rows[record.name].append(index)
    return rows


def _exact_name_pairs(
    left: Sequence[MatchRecord], right: Sequence[MatchRecord]
) -> set[tuple[int, int]]:
    by_name_right = _rows_by_name(right)
    pairs: set[tuple[int, int]] = set()
    for name, left_rows in _rows_by_name(left).items():
        right_rows = by_name_right.get(name)
        if not right_rows or len(left_rows) > EXACT_BLOCK_MAX or len(right_rows) > EXACT_BLOCK_MAX:
            continue
        pairs.update((a, b) for a in left_rows for b in right_rows)
    return pairs


def candidate_pairs(
    left: Sequence[MatchRecord],
    right: Sequence[MatchRecord],
    vectors: dict[str, np.ndarray],
) -> set[tuple[int, int]]:
    """Cross-list (left index, right index) pairs worth scoring."""
    left_matrix = _matrix(left, vectors)
    right_matrix = _matrix(right, vectors)
    pairs = _exact_name_pairs(left, right)
    pairs.update(_nearest(left_matrix, right_matrix, k=TOP_K))
    pairs.update((a, b) for b, a in _nearest(right_matrix, left_matrix, k=TOP_K))
    return pairs


__all__ = [
    "EmbedTexts",
    "candidate_pairs",
    "embed_unique",
    "unique_blocking_texts",
]
