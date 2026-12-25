"""Tests for the permission-aware search service."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock, patch

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.modules.search import (
    SearchFilters,
    accessible_project_ids,
    build_query_body,
)
from backend.modules.search.service import _access_filter, query

pytestmark = pytest.mark.unit


def _tenant_terms_values(filter_clauses: list[dict]) -> list[list[str]]:
    """Walk the OpenSearch filter list and pull every
    ``terms.tenant_id`` value list out, regardless of whether the
    clause sits at the top of ``filter`` or is nested in a
    ``bool.should`` group (the post-PR shape that pairs the
    explicit tenant terms with a ``must_not exists`` arm to also
    match NULL-tenant docs)."""
    out: list[list[str]] = []
    for clause in filter_clauses:
        terms = clause.get("terms", {}).get("tenant_id")
        if terms is not None:
            out.append(terms)
        for nested in clause.get("bool", {}).get("should", []):
            terms = nested.get("terms", {}).get("tenant_id")
            if terms is not None:
                out.append(terms)
    return out


def _has_null_tenant_arm(filter_clauses: list[dict]) -> bool:
    """True iff at least one filter clause contains a
    ``must_not exists`` arm on ``tenant_id`` — the half of the
    bool/should that lets NULL-tenant docs through."""
    for clause in filter_clauses:
        for nested in clause.get("bool", {}).get("should", []):
            must_not = nested.get("bool", {}).get("must_not", {})
            if must_not.get("exists", {}).get("field") == "tenant_id":
                return True
    return False


class TestAccessFilter:
    def test_admin_is_none(self) -> None:
        assert _access_filter(True, {uuid.uuid4()}) is None

    def test_non_admin_zero_projects_is_empty_terms(self) -> None:
        # Critical — a non-admin with no projects MUST get a
        # contradictory filter, never "no filter at all".
        clause = _access_filter(False, set())
        assert clause == {"terms": {"project_id": []}}

    def test_non_admin_emits_project_terms(self) -> None:
        pids = {uuid.uuid4(), uuid.uuid4()}
        clause = _access_filter(False, pids)
        assert clause is not None
        ids = clause["terms"]["project_id"]
        assert set(ids) == {str(p) for p in pids}
        # Sorted for stable request bodies (cache-friendly).
        assert ids == sorted(ids)


class TestBuildQueryBody:
    def test_empty_q_becomes_match_all(self) -> None:
        body = build_query_body(
            q="",
            filters=SearchFilters(),
            is_admin=True,
            accessible_ids=set(),
            size=10,
            from_=0,
        )
        assert body["query"]["bool"]["must"][0] == {"match_all": {}}

    def test_text_boosts_name_over_description(self) -> None:
        body = build_query_body(
            q="alpha",
            filters=SearchFilters(),
            is_admin=True,
            accessible_ids=set(),
            size=10,
            from_=0,
        )
        shoulds = body["query"]["bool"]["must"][0]["bool"]["should"]
        mm = next(s for s in shoulds if "multi_match" in s)["multi_match"]
        assert "name^3" in mm["fields"]

    def test_filters_composed_with_access(self) -> None:
        pid = uuid.uuid4()
        body = build_query_body(
            q="",
            filters=SearchFilters(kinds=("entity",), tags=("finance",)),
            is_admin=False,
            accessible_ids={pid},
            size=10,
            from_=0,
        )
        filters = body["query"]["bool"]["filter"]
        # One kind terms + one per tag term + one access terms.
        assert any(f.get("terms", {}).get("kind") == ["entity"] for f in filters)
        assert any(f.get("term", {}).get("tags") == "finance" for f in filters)
        assert any(f.get("terms", {}).get("project_id") == [str(pid)] for f in filters)

    def test_archived_hits_excluded_by_default(self) -> None:
        body = build_query_body(
            q="",
            filters=SearchFilters(),
            is_admin=True,
            accessible_ids=set(),
            size=10,
            from_=0,
        )
        filters = body["query"]["bool"]["filter"]
        assert any(
            f.get("bool", {}).get("must_not") == [{"exists": {"field": "archived_at"}}]
            for f in filters
        )

    def test_include_archived_omits_archived_filter(self) -> None:
        body = build_query_body(
            q="",
            filters=SearchFilters(include_archived=True),
            is_admin=True,
            accessible_ids=set(),
            size=10,
            from_=0,
        )
        filters = body["query"]["bool"]["filter"]
        assert not any("archived_at" in str(f) for f in filters)

    def test_tenant_id_adds_filter_clause(self) -> None:
        # When tenant_id is provided, the body MUST include
        # a terms.tenant_id filter at the OpenSearch layer. This is
        # the mechanical defense-in-depth — even if Postgres-side
        # accessible_project_ids returned a wrong-tenant project,
        # OpenSearch still excludes the doc.
        # Tenant-scoping transition: the tenant clause now sits inside a
        # bool.should that ALSO accepts NULL-tenant docs (legacy
        # rows haven't been backfilled yet) — assert both arms.
        tid = uuid.uuid4()
        body = build_query_body(
            q="",
            filters=SearchFilters(),
            is_admin=True,
            accessible_ids=set(),
            size=10,
            from_=0,
            tenant_id=tid,
        )
        filters = body["query"]["bool"]["filter"]
        assert _tenant_terms_values(filters) == [[str(tid)]]
        assert _has_null_tenant_arm(filters)

    def test_tenant_id_none_omits_filter(self) -> None:
        # Legacy unscoped path (sysadmin cross-tenant tooling). No
        # tenant filter — the absence is intentional.
        body = build_query_body(
            q="",
            filters=SearchFilters(),
            is_admin=True,
            accessible_ids=set(),
            size=10,
            from_=0,
            tenant_id=None,
        )
        filters = body["query"]["bool"]["filter"]
        assert not any(f.get("terms", {}).get("tenant_id") is not None for f in filters)

    def test_tenant_id_filter_is_in_filter_list_not_must(self) -> None:
        # Filter clauses don't contribute to scoring; must clauses do.
        # Tenant scoping must NEVER affect relevance ranking — it's a
        # binary include/exclude. Pinning placement so a refactor
        # can't accidentally move it into ``must``.
        tid = uuid.uuid4()
        body = build_query_body(
            q="alpha",
            filters=SearchFilters(),
            is_admin=False,
            accessible_ids={uuid.uuid4()},
            size=10,
            from_=0,
            tenant_id=tid,
        )
        # Confirm in filter, not in must.
        assert _tenant_terms_values(body["query"]["bool"]["filter"]) == [[str(tid)]]
        must_clauses = body["query"]["bool"]["must"]
        for clause in must_clauses:
            assert "tenant_id" not in str(clause)

    def test_admin_with_tenant_id_still_gets_tenant_filter(self) -> None:
        # An admin acting WITH a tenant context (e.g. tenant-scoped
        # admin tooling, or a future session impersonating a tenant)
        # gets the tenant filter even though the project_id ACL
        # filter is skipped (admins see all projects). This proves
        # tenant scoping is independent of the admin bypass on
        # project ACLs.
        tid = uuid.uuid4()
        body = build_query_body(
            q="",
            filters=SearchFilters(),
            is_admin=True,
            accessible_ids=set(),
            size=10,
            from_=0,
            tenant_id=tid,
        )
        filters = body["query"]["bool"]["filter"]
        # Admin → no project_id access filter.
        assert not any(f.get("terms", {}).get("project_id") for f in filters)
        # But tenant filter STILL present.
        assert _tenant_terms_values(filters) == [[str(tid)]]

    def test_size_and_from_pass_through(self) -> None:
        body = build_query_body(
            q="",
            filters=SearchFilters(),
            is_admin=True,
            accessible_ids=set(),
            size=50,
            from_=100,
        )
        assert body["size"] == 50
        assert body["from"] == 100

    def test_facets_requested(self) -> None:
        body = build_query_body(
            q="",
            filters=SearchFilters(),
            is_admin=True,
            accessible_ids=set(),
            size=10,
            from_=0,
        )
        for key in ("kind", "project_id", "owner_id", "tags", "glossary_terms", "quality_status"):
            assert key in body["aggs"]

    def test_restricted_asset_ids_are_excluded_before_hits_and_facets(self) -> None:
        app_id = uuid.uuid4()
        transform_id = uuid.uuid4()
        body = build_query_body(
            q="",
            filters=SearchFilters(),
            is_admin=False,
            accessible_ids={uuid.uuid4()},
            size=25,
            from_=0,
            excluded_asset_ids_by_kind={
                "app_workspace": {app_id},
                "transform": {transform_id},
            },
        )

        clauses = body["query"]["bool"]["must_not"]
        assert {
            (
                clause["bool"]["filter"][0]["term"]["kind"],
                tuple(clause["bool"]["filter"][1]["terms"]["id"]),
            )
            for clause in clauses
        } == {
            ("app_workspace", (str(app_id),)),
            ("transform", (str(transform_id),)),
        }


class TestAccessibleProjectIds:
    def test_owner_counts(self, db_session: Session, admin_user: User) -> None:
        project = Project(
            id=uuid.uuid4(),
            name="Owned",
            owner_id=admin_user.id,
        )
        db_session.add(project)
        db_session.commit()
        result = accessible_project_ids(db_session, admin_user.id)
        assert project.id in result

    def test_direct_membership_counts(
        self, db_session: Session, admin_user: User, normal_user: User
    ) -> None:
        from backend.models.projects.members import ProjectMember

        # Admin owns; normal user is a member.
        project = Project(id=uuid.uuid4(), name="Shared", owner_id=admin_user.id)
        db_session.add(project)
        db_session.commit()
        db_session.add(
            ProjectMember(
                id=uuid.uuid4(),
                project_id=project.id,
                user_id=normal_user.id,
                role_id=role_id_for_key(db_session, key="editor", tenant_id=None),
                added_by=admin_user.id,
            )
        )
        db_session.commit()
        result = accessible_project_ids(db_session, normal_user.id)
        assert project.id in result

    def test_no_access_for_unrelated_user(
        self, db_session: Session, admin_user: User, normal_user: User
    ) -> None:
        project = Project(id=uuid.uuid4(), name="Secret", owner_id=admin_user.id)
        db_session.add(project)
        db_session.commit()
        result = accessible_project_ids(db_session, normal_user.id)
        assert project.id not in result

    def test_tenant_id_filter_includes_null_tenant_rows(
        self, db_session: Session, admin_user: User
    ) -> None:
        """Tenant-scoping transition state: admin user has a tenant_id stamped
        on their User row, but the legacy Project they own still has
        tenant_id=NULL. The access walk must match those NULL-tenant
        rows alongside rows whose tenant matches, otherwise an admin
        with a stamped tenant_id sees zero accessible projects and
        every search returns 0 hits. Regression: that's exactly what
        was happening on production before the access predicate was
        relaxed."""
        admin_tenant = uuid.uuid4()
        legacy = Project(id=uuid.uuid4(), name="Legacy", owner_id=admin_user.id)
        scoped = Project(
            id=uuid.uuid4(),
            name="Scoped",
            owner_id=admin_user.id,
            tenant_id=admin_tenant,
        )
        other = Project(
            id=uuid.uuid4(),
            name="Other",
            owner_id=admin_user.id,
            tenant_id=uuid.uuid4(),
        )
        db_session.add_all([legacy, scoped, other])
        db_session.commit()

        result = accessible_project_ids(db_session, admin_user.id, tenant_id=admin_tenant)
        assert legacy.id in result, "NULL-tenant legacy project must match Phase-15 admin"
        assert scoped.id in result
        assert other.id not in result


class TestQueryAdmission:
    def test_non_admin_with_no_projects_short_circuits(self) -> None:
        with (
            patch("backend.modules.search.service.accessible_project_ids", return_value=set()),
            patch("backend.modules.search.sql_search.query_sql") as sql,
        ):
            result = query(MagicMock(), q="anything", user_id=uuid.uuid4())
        assert result.total == 0
        sql.assert_not_called()

    @pytest.mark.parametrize("tenant", [None, uuid.uuid4()])
    def test_admin_uses_live_sql_with_current_tenant(self, tenant) -> None:
        actor = uuid.uuid4()
        session = MagicMock()
        with (
            patch("backend.modules.search.service.accessible_project_ids") as access,
            patch("backend.modules.search.sql_search.query_sql") as sql,
        ):
            result = query(session, q="alpha", user_id=actor, is_admin=True, tenant_id=tenant)
        access.assert_not_called()
        assert result is sql.return_value
        assert sql.call_args.args == (session,)
        assert sql.call_args.kwargs["user_id"] == actor
        assert sql.call_args.kwargs["tenant_id"] == tenant
        assert sql.call_args.kwargs["accessible_ids"] is None

    @pytest.mark.parametrize("admin", [False, True])
    def test_project_key_allowlist_intersects_access(self, admin: bool) -> None:
        first, second, unrelated = (uuid.uuid4() for _ in range(3))
        with (
            patch(
                "backend.modules.search.service.accessible_project_ids",
                return_value={first, second},
            ),
            patch("backend.modules.search.sql_search.query_sql") as sql,
        ):
            query(
                MagicMock(),
                q="",
                user_id=uuid.uuid4(),
                is_admin=admin,
                granted_project_ids=[second, unrelated],
            )
        expected = {second, unrelated} if admin else {second}
        assert sql.call_args.kwargs["accessible_ids"] == expected

    @pytest.mark.parametrize("admin", [False, True])
    def test_empty_key_allowlist_never_calls_search(self, admin: bool) -> None:
        with (
            patch(
                "backend.modules.search.service.accessible_project_ids", return_value={uuid.uuid4()}
            ),
            patch("backend.modules.search.sql_search.query_sql") as sql,
        ):
            result = query(
                MagicMock(), q="", user_id=uuid.uuid4(), is_admin=admin, granted_project_ids=[]
            )
        assert result.total == 0
        sql.assert_not_called()

    def test_filters_exclusions_and_deep_offset_are_preserved(self) -> None:
        filters = SearchFilters(tags=("finance",), include_archived=True)
        excluded = {"app_workspace": {uuid.uuid4()}}
        with patch("backend.modules.search.sql_search.query_sql") as sql:
            query(
                MagicMock(),
                q="alpha",
                user_id=uuid.uuid4(),
                is_admin=True,
                filters=filters,
                size=200,
                from_=50_000,
                excluded_asset_ids_by_kind=excluded,
            )
        assert sql.call_args.kwargs["filters"] is filters
        assert sql.call_args.kwargs["from_"] == 50_000
        assert sql.call_args.kwargs["excluded_asset_ids_by_kind"] == excluded
