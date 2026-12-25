"""Caller-specific graph analytics with compact sparse topology and native loops."""

import random
from array import array
from collections.abc import Callable, Iterator, Mapping
from typing import Any

import numpy as np
from numba import njit
from scipy import sparse


class ScalarValues(Mapping[str, int]):
    def __init__(self, index: dict[str, int], values: np.ndarray):
        self.index, self._values = index, values

    def __getitem__(self, key: str) -> int:
        return int(self._values[self.index[key]])

    def __iter__(self) -> Iterator[str]:
        return iter(self.index)

    def __len__(self) -> int:
        return len(self.index)


class MetricValues(Mapping[str, dict[str, Any]]):
    def __init__(self, index, degree, communities, pagerank, betweenness):
        self.index, self.degree, self.labels = index, degree, communities
        self.pagerank, self.betweenness = pagerank, betweenness

    def __getitem__(self, key: str) -> dict[str, Any]:
        i = self.index[key]
        row: dict[str, Any] = {"degree": int(self.degree[i]), "community": int(self.labels[i])}
        if self.pagerank is not None:
            row.update(
                pagerank=round(float(self.pagerank[i]), 6),
                betweenness=round(float(self.betweenness[i]), 6),
            )
        return row

    def __iter__(self) -> Iterator[str]:
        return iter(self.index)

    def __len__(self) -> int:
        return len(self.index)

    def community_counts(self) -> list[dict[str, int]]:
        labels, counts = np.unique(self.labels, return_counts=True)
        return sorted(
            (
                {"id": int(label), "size": int(count)}
                for label, count in zip(labels, counts, strict=True)
            ),
            key=lambda row: (-row["size"], row["id"]),
        )


@njit
def _brandes_source(indptr, indices, reverse_ptr, reverse_indices, source, scores):
    n = len(indptr) - 1
    distance = np.full(n, -1, dtype=np.int64)
    sigma, dependency = np.zeros(n), np.zeros(n)
    queue = np.empty(n, dtype=np.int64)
    queue[0], distance[source], sigma[source] = source, 0, 1.0
    head, tail = 0, 1
    while head < tail:
        node = queue[head]
        head += 1
        for offset in range(indptr[node], indptr[node + 1]):
            neighbor = indices[offset]
            if distance[neighbor] < 0:
                distance[neighbor] = distance[node] + 1
                queue[tail] = neighbor
                tail += 1
            if distance[neighbor] == distance[node] + 1:
                sigma[neighbor] += sigma[node]
    for offset in range(tail - 1, -1, -1):
        node = queue[offset]
        for parent_offset in range(reverse_ptr[node], reverse_ptr[node + 1]):
            parent = reverse_indices[parent_offset]
            if distance[parent] + 1 == distance[node] and distance[parent] >= 0:
                dependency[parent] += sigma[parent] / sigma[node] * (1.0 + dependency[node])
        if node != source:
            scores[node] += dependency[node]


@njit
def _label_steps(indptr, indices, labels, queue, queued, head, tail, size, first):
    if first:
        np.random.seed(42)
    n, steps = len(labels), 0
    while size and steps < 100_000:
        node = queue[head]
        head = (head + 1) % n
        size -= 1
        queued[node] = False
        steps += 1
        if indptr[node] == indptr[node + 1]:
            continue
        counts = {np.int64(-1): np.int64(0)}
        maximum, chosen, ties = 0, labels[node], 0
        for offset in range(indptr[node], indptr[node + 1]):
            label = labels[indices[offset]]
            counts[label] = counts.get(label, 0) + 1
        for label, count in counts.items():
            if count > maximum:
                maximum, chosen, ties = count, label, 1
            elif count == maximum and count:
                ties += 1
                if np.random.randint(ties) == 0:
                    chosen = label
        if chosen == labels[node]:
            continue
        labels[node] = chosen
        for offset in range(indptr[node], indptr[node + 1]):
            neighbor = indices[offset]
            if labels[neighbor] != chosen and not queued[neighbor]:
                queued[neighbor] = True
                queue[tail] = neighbor
                tail = (tail + 1) % n
                size += 1
    return head, tail, size


def analyze_sparse_graph(
    nodes,
    edges,
    *,
    include_centralities: bool,
    progress: Callable[[str, int, int], None] | None = None,
):
    from backend.core.network.projections.viewer_analysis import ViewerAnalysis

    def checkpoint(phase: str, done: int, total: int):
        if progress is not None:
            progress(phase, done, total)

    index = {node: i for i, node in enumerate(sorted({str(node) for node in nodes}))}
    n = len(index)
    outgoing, incoming = np.zeros(n, dtype=np.int64), np.zeros(n, dtype=np.int64)
    sources, targets = array("q"), array("q")
    for source, target in edges:
        src, dst = index.get(str(source)), index.get(str(target))
        if src is None or dst is None:
            continue
        sources.append(src)
        targets.append(dst)
        outgoing[src] += 1
        incoming[dst] += 1
        if len(sources) % 100_000 == 0:
            checkpoint("graph_topology", len(sources), len(sources))
    matrix = sparse.csr_matrix(
        (
            np.ones(len(sources)),
            (np.frombuffer(sources, dtype=np.int64), np.frombuffer(targets, dtype=np.int64)),
        ),
        shape=(n, n),
    )
    del sources, targets
    matrix.sum_duplicates()
    matrix.data.fill(1.0)
    matrix.sort_indices()
    checkpoint("graph_topology", matrix.nnz, matrix.nnz)
    rank, scores = None, None
    if include_centralities and n:
        reverse = matrix.tocsc()
        scores = np.zeros(n)
        samples = random.Random(42).sample(range(n), min(128, n)) if n > 1000 else list(range(n))
        for count, source in enumerate(samples, 1):
            _brandes_source(
                matrix.indptr, matrix.indices, reverse.indptr, reverse.indices, source, scores
            )
            checkpoint("graph_betweenness", count, len(samples))
        if n > 2:
            if n <= 1000:
                scores /= (n - 1) * (n - 2)
            else:
                scores /= len(samples) * (n - 2)
                scores[samples] *= len(samples) / (len(samples) - 1)
        del reverse
        degree = np.diff(matrix.indptr)
        rank = np.full(n, 1.0 / n)
        dangling = degree == 0
        stochastic = matrix.copy()
        stochastic.data /= np.repeat(np.maximum(degree, 1), degree)
        for iteration in range(100):
            current = 0.85 * (stochastic.T @ rank + rank[dangling].sum() / n) + 0.15 / n
            error = np.abs(current - rank).sum()
            rank = current
            checkpoint("graph_pagerank", iteration + 1, 100)
            if error < n * 1.0e-6:
                break
        else:
            raise ValueError("Network relevance calculation did not converge")
        del stochastic
    labels = np.arange(n, dtype=np.int64)
    if n:
        undirected = (matrix + matrix.T).tocsr()
        undirected.sort_indices()
        queue = np.asarray(random.Random(42).sample(range(n), n), dtype=np.int64)
        queued = np.ones(n, dtype=np.bool_)
        head, tail, size, first = 0, 0, n, True
        while size:
            head, tail, size = _label_steps(
                undirected.indptr,
                undirected.indices,
                labels,
                queue,
                queued,
                head,
                tail,
                size,
                first,
            )
            first = False
            checkpoint("graph_communities", n - size, n)
        _, labels = np.unique(labels, return_inverse=True)
    metrics = MetricValues(index, outgoing + incoming, labels, rank, scores)
    return ViewerAnalysis(metrics, ScalarValues(index, incoming), ScalarValues(index, outgoing))
