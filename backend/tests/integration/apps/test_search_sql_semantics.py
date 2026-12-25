"""Complete SQL ranking, metadata and pagination against migrated runtime SQL."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event

from backend.config import settings
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.glossary_terms import AssetGlossaryTerm
from backend.models.assets.tags import AssetTag
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.models.operations.quality_runs import QualityRun
from backend.models.publishing import PublishedDataset
from backend.models.tables.data_quality_rules import DataQualityRule
from backend.modules.quality.status import QualityStatus, quality_status_for_assets
from backend.modules.search.service import SearchFilters, query

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def search_author(project, admin_user, provisioned_tenant):
    """Provision organizations before pinning reference writes to their tenant."""
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        yield


@pytest.fixture
def search(db_session, project, admin_user):
    def run(q="", *, filters=None, **kwargs):
        filters = filters or SearchFilters(project_ids=(str(project.id),))
        with (
            tenant_scope(project.tenant_id),
            principal_scope(AccessPrincipal("user", str(admin_user.id))),
        ):
            return query(
                db_session,
                q=q,
                user_id=admin_user.id,
                is_admin=True,
                tenant_id=project.tenant_id,
                filters=filters,
                **kwargs,
            )

    return run


def publication(project, owner, label, *, visibility="org", description=None):
    return PublishedDataset(
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_type="network",
        source_name_at_publish=label,
        published_by=owner.id,
        visibility=visibility,
        label=label,
        description=description,
    )


def test_token_or_name_weight_exact_promotion_and_full_description(
    db_session, project, admin_user, search
):
    description = "beta evidence " + "full details " * 1000
    rows = [
        publication(project, admin_user, "alpha beta"),
        publication(project, admin_user, "alpha"),
        publication(project, admin_user, "other", description=description),
        publication(project, admin_user, "unrelated"),
    ]
    db_session.add_all(rows)
    db_session.commit()
    result = search("alpha beta")
    assert result.total == 3
    assert result.hits[0].id == str(rows[0].id)
    assert result.hits[1].id == str(rows[1].id)
    assert result.hits[2].id == str(rows[2].id)
    assert result.hits[2].description == description
    assert search("ALPHA").total == 2
    assert search("evidence").total == 1


def test_complete_stable_pagination_totals_and_facet_bucket_contract(db_session, project, search):
    rows = [
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            canonical_name=f"Matching {index:03d}",
            entity_type="Person",
        )
        for index in range(73)
    ]
    db_session.add_all(rows)
    db_session.flush()
    for index, row in enumerate(rows):
        db_session.add(
            AssetTag(
                project_id=project.id,
                tenant_id=project.tenant_id,
                asset_kind="entity",
                asset_id=row.id,
                label=f"tag{index:03d}",
            )
        )
    db_session.commit()
    pages = [search("Matching", size=25, from_=offset) for offset in (0, 25, 50, 73, 50000)]
    assert [len(page.hits) for page in pages] == [25, 25, 23, 0, 0]
    assert all(page.total == 73 for page in pages)
    assert [hit.id for page in pages[:3] for hit in page.hits] == [str(row.id) for row in rows]
    assert all(page.facets["kind"] == [("entity", 73)] for page in pages)
    assert all(page.facets["quality_status"] == [("no_rules", 73)] for page in pages)
    assert pages[0].facets["tags"] == [(f"tag{index:03d}", 1) for index in range(50)]
    last_tag = search(
        "Matching", filters=SearchFilters(project_ids=(str(project.id),), tags=("tag072",))
    )
    assert last_tag.total == 1
    assert last_tag.hits[0].id == str(rows[-1].id)


def test_private_rows_never_affect_hits_total_facets_in_either_index_mode(
    db_session, project, admin_user, normal_user, search, monkeypatch
):
    mine = Conversation(
        project_id=project.id,
        tenant_id=project.tenant_id,
        user_id=admin_user.id,
        title="Matching mine",
    )
    private = Conversation(
        project_id=project.id,
        tenant_id=project.tenant_id,
        user_id=normal_user.id,
        title="Matching private",
    )
    own = publication(project, admin_user, "Matching own", visibility="personal")
    hidden = publication(project, normal_user, "Matching hidden", visibility="personal")
    shared = publication(project, normal_user, "Matching shared")
    db_session.add_all([mine, private, own, hidden, shared])
    db_session.flush()
    for row, kind in ((private, "conversation"), (hidden, "published_dataset")):
        db_session.add(
            AssetTag(
                project_id=project.id,
                tenant_id=project.tenant_id,
                asset_kind=kind,
                asset_id=row.id,
                label="secret",
            )
        )
    db_session.commit()
    for enabled in (False, True):
        monkeypatch.setattr(settings, "opensearch_enabled", enabled)
        result = search("Matching", size=1, from_=1)
        assert result.total == 3
        assert len(result.hits) == 1
        assert result.facets["kind"] == [("published_dataset", 2), ("conversation", 1)]
        assert result.facets["tags"] == []
        assert {hit.id for hit in search("Matching", size=200).hits} == {
            str(mine.id),
            str(own.id),
            str(shared.id),
        }


def test_filters_and_current_quality_use_full_matching_set(db_session, project, admin_user, search):
    rows = [publication(project, admin_user, f"Matching {i}") for i in range(6)]
    db_session.add_all(rows)
    db_session.flush()
    term = GlossaryTerm(term="Revenue", tenant_id=project.tenant_id, project_id=project.id)
    db_session.add(term)
    db_session.flush()
    now = datetime.now(UTC)
    for index, row in enumerate(rows):
        for tag in ("finance", "quarterly") if index < 5 else ("finance",):
            db_session.add(
                AssetTag(
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    asset_kind="published_dataset",
                    asset_id=row.id,
                    label=tag,
                )
            )
        db_session.add(
            AssetGlossaryTerm(
                tenant_id=project.tenant_id,
                asset_kind="published_dataset",
                asset_id=row.id,
                term_id=term.id,
            )
        )
        if index == 0:
            continue
        rule = DataQualityRule(
            tenant_id=project.tenant_id,
            asset_kind="published_dataset",
            asset_id=row.id,
            name="rule",
            rule_type="row_count",
            enabled=index != 5,
        )
        db_session.add(rule)
        db_session.flush()
        if index == 1:
            continue
        for outcome, when in (
            ("fail", now - timedelta(days=1)),
            ({2: "pass", 3: "error", 4: "fail", 5: "fail"}[index], now),
        ):
            db_session.add(
                QualityRun(
                    tenant_id=project.tenant_id,
                    rule_id=rule.id,
                    rule_name=rule.name,
                    rule_type=rule.rule_type,
                    asset_kind="published_dataset",
                    asset_id=row.id,
                    outcome=outcome,
                    ran_at=when,
                )
            )
    db_session.commit()
    result = search("Matching")
    assert {hit.id: hit.quality_status for hit in result.hits} == {
        str(row.id): status
        for row, status in zip(
            rows, ("no_rules", "not_run", "pass", "error", "fail", "no_rules"), strict=True
        )
    }
    assert result.facets["tags"] == [("finance", 6), ("quarterly", 5)]
    assert result.facets["glossary_terms"] == [("Revenue", 6)]
    filters = SearchFilters(
        project_ids=(str(project.id),),
        kinds=("published_dataset",),
        owner_ids=(str(admin_user.id),),
        tags=("finance", "quarterly"),
        glossary_terms=("Revenue",),
        quality_statuses=("pass",),
    )
    filtered = search("Matching", filters=filters)
    assert filtered.total == 1
    assert filtered.hits[0].id == str(rows[2].id)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        canonical = quality_status_for_assets(
            db_session, [("published_dataset", row.id) for row in rows], tenant_id=project.tenant_id
        )
    assert canonical[("published_dataset", rows[2].id)] is QualityStatus.PASS
    assert len(canonical) == 6


def test_sql_uses_one_result_query_not_one_call_per_kind(db_session, search):
    statements = []

    def record(_connection, _cursor, statement, _parameters, _context, _many):
        if "search_candidates AS MATERIALIZED" in statement:
            statements.append(statement)

    event.listen(db_session.get_bind(), "before_cursor_execute", record)
    try:
        search("Missing")
    finally:
        event.remove(db_session.get_bind(), "before_cursor_execute", record)
    assert len(statements) == 1


def test_global_virtual_workspace_and_archived_filter(db_session, project, admin_user, search):
    virtual = search(project.name, filters=SearchFilters(kinds=("model_studio",)))
    assert virtual.total == 1
    assert virtual.hits[0].id == str(project.id)
    assert virtual.hits[0].project_id is None
    row = publication(project, admin_user, "Archived match")
    row.archived_at = datetime.now(UTC)
    db_session.add(row)
    db_session.commit()
    assert search("Archived match").total == 0
    restored = search(
        "Archived match",
        filters=SearchFilters(project_ids=(str(project.id),), include_archived=True),
    )
    assert restored.total == 1
    assert restored.hits[0].archived_at is not None


def test_glossary_cross_tenant_term_is_not_metadata_for_visible_parent(
    db_session, project, admin_user, search, provisioned_tenant
):
    row = publication(project, admin_user, "Matching publication")
    db_session.add(row)
    db_session.flush()
    term = GlossaryTerm(term="Hidden tenant term", tenant_id=provisioned_tenant.id)
    with tenant_scope(provisioned_tenant.id):
        db_session.add(term)
        db_session.flush()
    db_session.add(
        AssetGlossaryTerm(
            tenant_id=project.tenant_id,
            asset_kind="published_dataset",
            asset_id=row.id,
            term_id=term.id,
        )
    )
    db_session.commit()
    result = search("Matching")
    assert result.total == 1
    assert result.hits[0].glossary_terms == ()
    assert result.facets["glossary_terms"] == []


def test_text_search_can_include_archived_entities(db_session, project, search):
    active = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        canonical_name="Matching archived entity",
        entity_type="Person",
    )
    archived = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        canonical_name="Matching archived entity",
        entity_type="Person",
        archived_at=datetime.now(UTC),
    )
    db_session.add_all([active, archived])
    db_session.commit()
    ordinary = search("Matching archived entity")
    assert ordinary.total == 1
    assert ordinary.hits[0].id == str(active.id)
    including = search(
        "Matching archived entity",
        filters=SearchFilters(
            project_ids=(str(project.id),), kinds=("entity",), include_archived=True
        ),
    )
    assert including.total == 2
    assert {hit.id for hit in including.hits} == {str(active.id), str(archived.id)}
    assert including.facets["kind"] == [("entity", 2)]


def test_audience_exclusions_apply_before_totals_and_metadata(
    db_session, project, admin_user, search
):
    visible = publication(project, admin_user, "Matching visible")
    hidden = publication(project, admin_user, "Matching audience restricted")
    db_session.add_all([visible, hidden])
    db_session.flush()
    db_session.add(
        AssetTag(
            project_id=project.id,
            tenant_id=project.tenant_id,
            asset_kind="published_dataset",
            asset_id=hidden.id,
            label="secret",
        )
    )
    db_session.commit()
    result = search("Matching", excluded_asset_ids_by_kind={"published_dataset": {hidden.id}})
    assert result.total == 1
    assert result.hits[0].id == str(visible.id)
    assert result.facets["tags"] == []
    assert result.facets["kind"] == [("published_dataset", 1)]


def test_project_key_scope_is_applied_to_live_admin_candidates(
    db_session, project, admin_user, search
):
    from backend.models.projects.projects import Project

    other = Project(name="Other project", tenant_id=project.tenant_id, owner_id=admin_user.id)
    db_session.add(other)
    db_session.flush()
    visible = publication(project, admin_user, "Matching scoped")
    hidden = publication(other, admin_user, "Matching outside key scope")
    db_session.add_all([visible, hidden])
    db_session.commit()
    result = search("Matching", filters=SearchFilters(), granted_project_ids=[project.id])
    assert result.total == 1
    assert result.hits[0].id == str(visible.id)
    assert result.facets["project_id"] == [(str(project.id), 1)]


def test_exact_name_stays_first_when_description_repeats_search_terms(
    db_session, project, admin_user, search
):
    exact = publication(project, admin_user, "alpha")
    repetitive = publication(project, admin_user, "other", description="alpha evidence " * 1000)
    db_session.add_all([exact, repetitive])
    db_session.commit()
    result = search("alpha")
    assert result.total == 2
    assert [hit.id for hit in result.hits] == [str(exact.id), str(repetitive.id)]
    assert result.hits[1].description == repetitive.description
