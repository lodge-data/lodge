"""A short property-ordered page read through index candidates is the full sort's page."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology import entity_visibility_page
from backend.modules.ontology.entity_order_candidates import OrderCandidates, order_candidates
from backend.modules.ontology.property_values.service import sync_entity_property_values
from backend.modules.permissions import add_member
from backend.tests.support.guest_access import define_dimension
from backend.tests.support.protected_values import protect_property

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

# More entities than a limit-3 candidate window (3 * 4 + 64 = 76) holds, so the
# cutoff proof is exercised rather than an exhaustive scan.
COUNT = 120


def _define(db_session: Session, project: Project, name: str, value_type: str) -> None:
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name=name, value_type=value_type
        )
    )
    db_session.flush()


def _entity(db_session: Session, project: Project, name: str, properties: dict) -> Entity:
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="story",
        canonical_name=name,
        aliases=[],
        properties=properties,
        mention_count=1,
        context_summary="",
    )
    db_session.add(entity)
    db_session.flush()
    sync_entity_property_values(db_session, entity)
    return entity


def _seed(db_session: Session, project: Project) -> dict[str, Entity]:
    _define(db_session, project, "published_at", "date")
    _define(db_session, project, "score", "number")
    entities: dict[str, Entity] = {}
    for index in range(COUNT):
        day = 1 + index % 28
        # Mix instants with bare days, repeat scores so ties straddle the
        # window's edge, and leave some rows without a value at all.
        published = (
            f"2026-08-{day:02d}" if index % 5 == 0 else f"2026-08-{day:02d}T{index % 24:02d}:00:00Z"
        )
        properties: dict[str, Any] = {"published_at": published}
        if index % 7:
            properties["score"] = index // 3
        entities[f"story-{index:03d}"] = _entity(
            db_session, project, f"story-{index:03d}", properties
        )
    db_session.commit()
    return entities


def _names(client: TestClient, project: Project, **params: object) -> list[str]:
    query: dict[str, object] = {"project_id": str(project.id), "entity_type": "story"}
    query.update(params)
    response = client.get("/api/ontology/entities/page", params=query)
    assert response.status_code == 200, response.text
    return [row["canonical_name"] for row in response.json()["items"]]


class _Spy:
    def __init__(self) -> None:
        self.calls: list[OrderCandidates | None] = []

    def __call__(self, *args: Any, **kwargs: Any) -> OrderCandidates | None:
        result = order_candidates(*args, **kwargs)
        self.calls.append(result)
        return result


def _both(
    monkeypatch: pytest.MonkeyPatch, client: TestClient, project: Project, **params: object
) -> tuple[list[str], list[str], _Spy]:
    spy = _Spy()
    monkeypatch.setattr(entity_visibility_page, "order_candidates", spy)
    fast = _names(client, project, **params)
    monkeypatch.setattr(entity_visibility_page, "order_candidates", lambda *a, **k: None)
    full = _names(client, project, **params)
    return fast, full, spy


@pytest.mark.parametrize(
    "order_by", ["published_at:desc", "published_at:asc", "score:desc", "score:asc"]
)
@pytest.mark.parametrize("limit,offset", [(3, 0), (6, 0), (3, 40), (120, 0)])
def test_candidate_page_matches_the_full_sort(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    order_by: str,
    limit: int,
    offset: int,
) -> None:
    _seed(db_session, project)
    fast, full, spy = _both(
        monkeypatch, admin_client, project, order_by=order_by, limit=limit, offset=offset
    )
    assert fast == full
    assert len(spy.calls) == 1 and spy.calls[0] is not None


def _walk(client: TestClient, project: Project, order_by: str, limit: int) -> list[str]:
    names: list[str] = []
    cursor: str | None = None
    while True:
        query: dict[str, object] = {
            "project_id": str(project.id),
            "entity_type": "story",
            "order_by": order_by,
            "limit": limit,
        }
        if cursor:
            query["cursor"] = cursor
        response = client.get("/api/ontology/entities/page", params=query)
        assert response.status_code == 200, response.text
        body = response.json()
        names.extend(row["canonical_name"] for row in body["items"])
        cursor = body.get("next_cursor")
        if not cursor:
            return names


@pytest.mark.parametrize("order_by", ["published_at:desc", "score:asc"])
def test_cursor_walk_through_candidates_matches_the_full_sort(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    order_by: str,
) -> None:
    _seed(db_session, project)
    spy = _Spy()
    monkeypatch.setattr(entity_visibility_page, "order_candidates", spy)
    fast = _walk(admin_client, project, order_by, 7)
    monkeypatch.setattr(entity_visibility_page, "order_candidates", lambda *a, **k: None)
    full = _walk(admin_client, project, order_by, 7)

    assert fast == full
    assert len(fast) == len(set(fast)) == COUNT
    # Cursor pages after the first also took the candidate path.
    assert sum(1 for call in spy.calls if call is not None) > 1


def test_short_page_proves_itself_without_the_full_sort(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(db_session, project)
    verdicts: list[bool] = []
    proves = OrderCandidates.proves

    def record(self: OrderCandidates, sort_values: Any, limit: int) -> bool:
        verdicts.append(proves(self, sort_values, limit))
        return verdicts[-1]

    monkeypatch.setattr(OrderCandidates, "proves", record)
    spy = _Spy()
    monkeypatch.setattr(entity_visibility_page, "order_candidates", spy)
    assert len(_names(admin_client, project, order_by="published_at:desc", limit=6)) == 6
    candidates = spy.calls[0]
    assert candidates is not None and candidates.cutoff is not None
    assert len(candidates.entity_ids) < COUNT
    assert verdicts == [True]


def test_a_withheld_top_value_falls_back_to_the_callers_own_order(
    user_client: TestClient,
    db_session: Session,
    normal_user: User,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Candidates come from raw values the caller may not read. The guarded
    page query still decides each entity's sort value, so a protected top value
    sorts that entity with the unvalued tail, exactly as the full sort does."""

    entities = _seed(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    top = sorted(
        (e for e in entities.values() if "score" in e.properties),
        key=lambda e: e.properties["score"],
        reverse=True,
    )[:10]
    defined = define_dimension(db_session, project, "scoring", ["staff"])
    for entity in top:
        protect_property(db_session, defined, entity.id, "score", "staff")
    db_session.commit()

    fast, full, _ = _both(monkeypatch, user_client, project, order_by="score:desc", limit=6)
    assert fast == full
    assert not {entity.canonical_name for entity in top} & set(fast)


def test_proof_rejects_a_tie_at_the_cutoff_and_a_short_page() -> None:
    candidates = OrderCandidates(key="k", entity_ids=[], cutoff=10, descending=True)
    assert candidates.proves([30, 20, 11], 3)
    assert not candidates.proves([30, 20, 10], 3)
    assert not candidates.proves([30, 20], 3)
    assert not candidates.proves([30, 20, None], 3)
    ascending = OrderCandidates(key="k", entity_ids=[], cutoff=10, descending=False)
    assert ascending.proves([1, 2, 9], 3)
    assert not ascending.proves([1, 2, 10], 3)
    exhaustive = OrderCandidates(key="k", entity_ids=[], cutoff=None, descending=True)
    assert exhaustive.proves([3, 2, 1], 3)
    assert not exhaustive.proves([3, 2, None], 3)
