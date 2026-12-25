from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional


@dataclass
class BatchEmbeddingJob:
    """Tracks a submitted batch embedding job."""

    job_id: str
    provider: str
    total_requests: int
    status: str = "pending"  # pending, running, complete, failed
    output_file_id: Optional[str] = None
    error: Optional[str] = None
    funding_admission_id: str | None = None
    completed_requests: int | None = None


class EmbeddingProvider(ABC):
    @abstractmethod
    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Generate embeddings for a batch of texts (synchronous/inline).
        Returns a list of float vectors, one per input text."""
        ...

    @abstractmethod
    async def embed_query(self, query: str) -> list[float]:
        """Generate an embedding for a single query string."""
        ...

    @abstractmethod
    def dimension(self) -> int:
        """Return the dimensionality of the embedding vectors produced by this provider."""
        ...

    async def available_dimension(self) -> int | None:
        """Vector size for the ambient tenant, or None while it has no search model.

        For callers that work without vectors: ingestion keeps documents
        ``pending_embedding`` and the research agent runs without document
        search. A provider built from one model always has a dimension.
        """
        return self.dimension()

    def supports_batch(self) -> bool:
        """Whether this provider supports async batch embedding (submit/poll/retrieve)."""
        return False

    async def submit_batch(self, texts: list[str], custom_ids: list[str]) -> BatchEmbeddingJob:
        """Submit texts for async batch embedding. Returns a job handle for polling."""
        raise NotImplementedError("This provider does not support batch embedding")

    async def poll_batch(self, job: BatchEmbeddingJob) -> BatchEmbeddingJob:
        """Check status of a batch job. Returns updated job with current status."""
        raise NotImplementedError("This provider does not support batch embedding")

    async def retrieve_batch_results(self, job: BatchEmbeddingJob) -> dict[str, list[float]]:
        """Retrieve results of a completed batch. Returns {custom_id: embedding}."""
        raise NotImplementedError("This provider does not support batch embedding")
