from backend.core.embeddings.base import EmbeddingProvider
from backend.core.embeddings.google_ai_studio import GoogleAIStudioEmbeddingProvider
from backend.core.embeddings.openai import OpenAIEmbeddingProvider
from backend.core.llm.dispatch import EmbeddingConfig


def build_embedding_provider(config: EmbeddingConfig) -> EmbeddingProvider:
    if config.provider == "google_ai_studio":
        return GoogleAIStudioEmbeddingProvider(
            api_key=config.api_key,
            model=config.model,
            dimensions=config.dimensions,
            api_base=config.base_url,
        )
    return OpenAIEmbeddingProvider(
        api_key=config.api_key,
        model=config.model,
        dimensions=config.dimensions,
        base_url=config.base_url,
        expected_artifact_sha256=config.expected_artifact_sha256,
        provider=config.provider,
    )
