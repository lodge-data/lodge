"""Embedding-similarity fallback for open-vocab -> defined-type resolution.

These exercise the resolver logic with a deterministic fake encoder (no served
model): a raw surface and each defined-type render map to a small concept vector,
so a semantically-related raw label resolves via cosine even though character
similarity is low.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.models.projects.projects import Project
from backend.modules.ontology import create_relationship_type, create_type_definition
from backend.modules.ontology.vocabulary_resolution import (
    resolve_entity_type_surface,
    resolve_relationship_surface,
)
from backend.modules.ontology.vocabulary_resolution.type_embeddings import (
    EMBEDDING_MATCH_REASON,
    TypeEmbeddingContext,
)


# A tiny, collision-free semantic space. Type renders are keyed on the
# unambiguous "(name)" token the renderer always emits; raw surfaces are keyed
# exactly. "firm"~organization and "works for"~employed_by are near neighbors;
# "comet" is far from every axis (cosine ~0.58 < the 0.85 gate).
def _vector_for(text: str) -> list[float]:
    low = text.lower()
    if low == "firm":
        return [0.95, 0.31, 0.0]  # cosine ~0.95 with organization
    if low == "works for":
        return [0.0, 0.10, 0.995]  # cosine ~0.995 with employed_by
    if low == "comet":
        return [0.58, 0.58, 0.58]
    if "(organization)" in low:
        return [1.0, 0.0, 0.0]
    if "(person)" in low:
        return [0.0, 1.0, 0.0]
    if "(employed_by)" in low:
        return [0.0, 0.0, 1.0]
    return [0.0, 0.0, 0.0]


class _FakeEncoder:
    def __init__(self) -> None:
        self.embedded: list[str] = []

    def __call__(self, texts: list[str]) -> list[list[float]]:
        self.embedded.extend(texts)
        return [_vector_for(text) for text in texts]


def _context(encoder: _FakeEncoder) -> TypeEmbeddingContext:
    return TypeEmbeddingContext(embed_texts=encoder)


def _seed_org_and_person(db_session: Session, project: Project) -> None:
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="organization",
        display_name="Organization",
        description="A company, firm, agency, or other organization.",
    )
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="person",
        display_name="Person",
        description="An individual human being.",
    )
    db_session.commit()


def test_embedding_fallback_resolves_semantic_entity_type(
    db_session: Session, project: Project
) -> None:
    _seed_org_and_person(db_session, project)
    encoder = _FakeEncoder()

    # "firm" shares almost no characters with "organization" -> no string winner.
    string_only = resolve_entity_type_surface(
        db_session, tenant_id=project.tenant_id, project_id=project.id, raw_type="firm"
    )
    assert string_only.resolved is False

    # With the encoder, the semantic neighbor resolves.
    resolved = resolve_entity_type_surface(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        raw_type="firm",
        embedding=_context(encoder),
    )
    assert resolved.resolved is True
    assert resolved.canonical_entity_type == "organization"
    assert resolved.candidates[0].match_reason == EMBEDDING_MATCH_REASON
    assert resolved.confidence >= 0.85


def test_embedding_fallback_below_threshold_stays_unresolved(
    db_session: Session, project: Project
) -> None:
    _seed_org_and_person(db_session, project)
    resolved = resolve_entity_type_surface(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        raw_type="comet",
        embedding=_context(_FakeEncoder()),
    )
    # Embedded, but cosine to every defined type is below the gate -> propose-new.
    assert resolved.resolved is False
    assert resolved.canonical_entity_type is None


def test_embedding_context_caches_type_renders_across_calls(
    db_session: Session, project: Project
) -> None:
    _seed_org_and_person(db_session, project)
    encoder = _FakeEncoder()
    context = _context(encoder)

    for raw in ("firm", "firm"):
        resolve_entity_type_surface(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            raw_type=raw,
            embedding=context,
        )

    # Each defined-type render and the raw surface are embedded exactly once,
    # despite two resolver calls -> the context cache holds across the pass.
    org_renders = [t for t in encoder.embedded if "organization" in t.lower()]
    firm_surfaces = [t for t in encoder.embedded if t == "firm"]
    assert len(org_renders) == 1
    assert len(firm_surfaces) == 1


def test_embedding_fallback_respects_relationship_endpoints(
    db_session: Session, project: Project
) -> None:
    _seed_org_and_person(db_session, project)
    create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="employed_by",
        display_name="Employed By",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_one",
        description="A person is employed by an organization.",
    )
    db_session.commit()

    # Compatible endpoints: the semantic neighbor resolves.
    ok = resolve_relationship_surface(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        raw_predicate="works for",
        from_entity_type="person",
        to_entity_type="organization",
        embedding=_context(_FakeEncoder()),
    )
    assert ok.resolved is True
    assert ok.canonical_relationship_type == "employed_by"
    assert ok.candidates[0].match_reason == EMBEDDING_MATCH_REASON

    # Reversed endpoints: the only candidate is endpoint-ineligible, so the
    # encoder is never allowed to propose it.
    blocked = resolve_relationship_surface(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        raw_predicate="works for",
        from_entity_type="organization",
        to_entity_type="person",
        embedding=_context(_FakeEncoder()),
    )
    assert blocked.resolved is False


def test_short_encoder_response_fails_loud(db_session: Session, project: Project) -> None:
    import pytest

    _seed_org_and_person(db_session, project)

    def _truncating_encoder(texts: list[str]) -> list[list[float]]:
        # A partial response: one fewer vector than requested.
        return [[1.0, 0.0, 0.0]] * (len(texts) - 1)

    context = TypeEmbeddingContext(embed_texts=_truncating_encoder)
    with pytest.raises(ValueError, match="encoder returned"):
        resolve_entity_type_surface(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            raw_type="firm",
            embedding=context,
        )


def test_exact_name_resolves_without_embedding(db_session: Session, project: Project) -> None:
    _seed_org_and_person(db_session, project)
    # Backward compatible: a string winner resolves with no encoder involved.
    resolved = resolve_entity_type_surface(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        raw_type="Organization",
    )
    assert resolved.resolved is True
    assert resolved.canonical_entity_type == "organization"
    assert resolved.candidates[0].match_reason == "name"


@pytest.mark.parametrize("with_receipts", [False, True])
def test_context_builder_threads_session_to_active_embedder(
    db_session: Session, project: Project, monkeypatch, with_receipts: bool
) -> None:
    """The 'active' embedding provider resolves the project's configured
    embedder THROUGH the session; forgetting to pass it silently disables the
    semantic fallback (regression: context builder called the embedder factory
    without session, so active-provider contracts yielded no context)."""

    from backend.models.knowledge.identity_resolution import EntityResolutionContract
    from backend.modules.ontology.vocabulary_resolution import (
        project_type_embedding_context,
    )

    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="*",
            version=1,
            enabled=True,
            strategy="probabilistic_auto",
            splink_blocking_config={
                "embedding_model_version": "active-test-1",
                "embedding_model": "test-embedder",
                "embedding_provider": "active",
            },
        )
    )
    db_session.commit()

    captured: dict[str, object] = {}

    def _fake_factory(blocking_config, *, session=None):
        from backend.modules.ontology.identity_resolution.candidates.embedding_inputs import (
            EmbeddingBatch,
        )

        captured["session"] = session

        def encode(texts):
            vectors = [[1.0, 0.0]] * len(texts)
            if with_receipts:
                return EmbeddingBatch(vectors, [uuid.uuid4() for _ in texts])
            return vectors

        return encode, "active-test-1"

    # The builder imports the factory lazily from the candidates module at call
    # time, so patch the source module attribute.
    import backend.modules.ontology.identity_resolution.candidates.entity_embedder as ee

    monkeypatch.setattr(ee, "entity_embedder_from_blocking_config", _fake_factory)

    if with_receipts:
        with pytest.raises(ValueError, match="cannot discard source receipts"):
            context = project_type_embedding_context(
                db_session, tenant_id=project.tenant_id, project_id=project.id
            )
            assert context is not None
            context.embed_texts(["new type"])
    else:
        context = project_type_embedding_context(
            db_session, tenant_id=project.tenant_id, project_id=project.id
        )
        assert context is not None
        assert context.embed_texts(["new type"]) == [[1.0, 0.0]]
    assert captured["session"] is db_session


def test_remote_embed_texts_works_inside_running_event_loop() -> None:
    """The embed callable is invoked from sync code running INSIDE a loop (the
    entities asset drives extraction via run_until_complete, and binding embeds
    mid-persist). asyncio.run would raise RuntimeError there; the wrapper must
    route through a private loop instead (regression: 55 documents failed with
    'asyncio.run() cannot be called from a running event loop')."""

    import asyncio

    from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
        _remote_embed_texts,
    )

    class _FakeProvider:
        loops = []

        async def embed_texts(self, texts):
            self.loops.append(asyncio.get_running_loop())
            await asyncio.sleep(0)
            return [[1.0, 0.0] for _ in texts]

    provider = _FakeProvider()
    embed = _remote_embed_texts(provider)

    # Plain sync context (no loop): works.
    assert embed(["a", "b"]) == [[1.0, 0.0], [1.0, 0.0]]

    # Sync call INSIDE a running loop: must not raise.
    async def _inside_loop():
        return embed(["c"])

    loop = asyncio.new_event_loop()
    try:
        result = loop.run_until_complete(_inside_loop())
    finally:
        loop.close()
    assert result == [[1.0, 0.0]]
    assert len(provider.loops) == 2
    assert provider.loops[0] is provider.loops[1]


def test_remote_embed_texts_preserves_order_across_concurrent_requests() -> None:
    import asyncio

    from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
        _remote_embed_texts,
    )

    class _FakeProvider:
        active = 0
        max_active = 0

        async def embed_texts(self, texts):
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            await asyncio.sleep(0.01)
            self.active -= 1
            return [[float(text)] for text in texts]

    provider = _FakeProvider()
    embed = _remote_embed_texts(provider, request_concurrency=4)

    assert embed([str(index) for index in range(10)]) == [[float(index)] for index in range(10)]
    assert provider.max_active == 4


def test_type_embedding_cache_eliminates_repeat_encoder_calls(
    db_session: Session, project: Project
) -> None:
    """First context build embeds every live type render once and persists;
    a second build embeds NOTHING (hash-matched hits seed the cache); editing
    a definition re-embeds exactly that render and replaces its row."""
    from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
    from backend.models.knowledge.ontology_type_embeddings import OntologyTypeEmbedding
    from backend.modules.ontology.vocabulary_resolution.type_embeddings import (
        warm_type_embedding_cache,
    )

    _seed_org_and_person(db_session, project)

    calls: list[list[str]] = []

    def _counting_encoder(texts: list[str]) -> list[list[float]]:
        calls.append(list(texts))
        return [[1.0, 0.0, 0.0] for _ in texts]

    context = TypeEmbeddingContext(embed_texts=_counting_encoder)
    embedded = warm_type_embedding_cache(
        db_session,
        context=context,
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_version="enc-test-1",
    )
    db_session.commit()
    assert embedded == 2  # organization + person renders
    assert len(calls) == 1  # ONE batch

    # Second pass (a new document): zero encoder calls.
    calls.clear()
    fresh = TypeEmbeddingContext(embed_texts=_counting_encoder)
    embedded = warm_type_embedding_cache(
        db_session,
        context=fresh,
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_version="enc-test-1",
    )
    assert embedded == 0
    assert calls == []
    assert len(fresh._cache) == 2

    # Vocabulary edit -> render hash changes -> exactly one re-embed, row replaced.
    org = db_session.exec(
        select(EntityTypeDefinition).where(
            col(EntityTypeDefinition.project_id) == project.id,
            col(EntityTypeDefinition.name) == "organization",
        )
    ).one()
    org.type_aliases = ["firm"]
    db_session.add(org)
    db_session.commit()

    calls.clear()
    third = TypeEmbeddingContext(embed_texts=_counting_encoder)
    embedded = warm_type_embedding_cache(
        db_session,
        context=third,
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_version="enc-test-1",
    )
    db_session.commit()
    assert embedded == 1
    assert len(calls) == 1 and len(calls[0]) == 1

    rows = db_session.exec(
        select(OntologyTypeEmbedding).where(
            col(OntologyTypeEmbedding.project_id) == project.id,
            col(OntologyTypeEmbedding.model_version) == "enc-test-1",
        )
    ).all()
    assert len(rows) == 2  # replaced in place, not duplicated

    # A different encoder version is an isolated keyspace.
    calls.clear()
    other = TypeEmbeddingContext(embed_texts=_counting_encoder)
    embedded = warm_type_embedding_cache(
        db_session,
        context=other,
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_version="enc-test-2",
    )
    assert embedded == 2
