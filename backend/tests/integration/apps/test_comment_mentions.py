"""Comment mention extraction and resolution integration tests."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.comments.mentions import (
    extract_mention_tokens,
    resolve_mentions_to_users,
    resolve_tokens_to_users,
)
from backend.tests.integration.apps.comment_mentions_test_helpers import add_member, make_user

pytestmark = pytest.mark.integration


class TestExtractMentionTokens:
    def test_simple(self) -> None:
        assert extract_mention_tokens("hey @alice ping") == {"alice"}

    def test_multiple(self) -> None:
        assert extract_mention_tokens("@bob @carol pls review") == {"bob", "carol"}

    def test_dedup_via_set(self) -> None:
        assert extract_mention_tokens("@bob said @bob") == {"bob"}

    def test_case_folded(self) -> None:
        assert extract_mention_tokens("@Alice and @ALICE") == {"alice"}

    def test_empty_body(self) -> None:
        assert extract_mention_tokens("") == set()

    def test_email_in_body(self) -> None:
        # A literal email "you can reach mark@lodge.dev" produces
        # ``{lodge.dev}`` because dot is a valid token character.
        # Not perfect UX but acceptable for v1 - the resolver step
        # then drops it (no project member's local-part matches
        # ``lodge.dev``), so no one is incorrectly notified. The
        # frontend autocomplete in a later change will steer users
        # toward unambiguous mention syntax.
        assert extract_mention_tokens("reach mark@lodge.dev") == {"lodge.dev"}

    def test_punctuation_around_token(self) -> None:
        assert extract_mention_tokens("(@bob)") == {"bob"}
        assert extract_mention_tokens("@bob, @carol!") == {"bob", "carol"}

    def test_token_chars_only(self) -> None:
        # ``+`` is intentionally NOT a token character so "+1" doesn't
        # falsely register on user emails like ``alice+test@x``.
        assert extract_mention_tokens("@alice+test") == {"alice"}

    def test_bare_at(self) -> None:
        assert extract_mention_tokens("@@ @ ") == set()

    def test_token_length_capped_at_64(self) -> None:
        # RFC 5321 section 4.5.3.1 caps email local-parts at 64. Any token
        # past that is sliced - this stops a "@" + 16-KiB-of-letters
        # body from producing a single multi-KB token that pollutes
        # log lines and pointlessly hits the dict lookup.
        long_input = "@" + ("a" * 100) + " end"
        tokens = extract_mention_tokens(long_input)
        assert len(tokens) == 1
        assert all(len(t) <= 64 for t in tokens)


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


class TestResolveMentionsToUsers:
    def test_resolves_member(self, db_session: Session, project: Project, admin_user: User) -> None:
        bob = make_user(db_session, "bob@test.local", project=project)
        add_member(db_session, project=project, user=bob)
        recipients = resolve_mentions_to_users(
            db_session,
            body="hey @bob check this",
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        assert recipients == {bob.id}

    def test_resolves_owner_without_member_row(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Owner is admin_user; no project_members row exists for owners.
        admin_user.tenant_id = project.tenant_id
        db_session.commit()
        recipients = resolve_mentions_to_users(
            db_session,
            body="@admin you own this",
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        assert recipients == {admin_user.id}

    def test_excludes_self_mention(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        bob = make_user(db_session, "bob@test.local", project=project)
        add_member(db_session, project=project, user=bob)
        admin_user.tenant_id = project.tenant_id
        db_session.commit()
        recipients = resolve_mentions_to_users(
            db_session,
            body="@bob @admin",
            project_id=project.id,
            tenant_id=project.tenant_id,
            exclude_user_id=bob.id,
        )
        assert recipients == {admin_user.id}

    def test_skips_non_member(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Outsider has no project_member row - token must not resolve.
        outsider = make_user(db_session, "ghost@test.local", project=project)
        recipients = resolve_mentions_to_users(
            db_session,
            body="@ghost outside this project",
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        assert outsider.id not in recipients
        assert recipients == set()

    def test_inactive_user_skipped(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        bob = make_user(db_session, "bob@test.local", project=project)
        add_member(db_session, project=project, user=bob)
        bob.is_active = False
        db_session.add(bob)
        db_session.commit()
        recipients = resolve_mentions_to_users(
            db_session,
            body="@bob ping",
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        assert recipients == set()

    def test_collision_dropped_silently(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Two project members with the SAME local-part ``alice`` -
        # the token must silently drop (no notification fires) so we
        # never page the wrong person.
        alice1 = make_user(db_session, "alice@one.test", project=project)
        alice2 = make_user(db_session, "alice@two.test", project=project)
        add_member(db_session, project=project, user=alice1)
        add_member(db_session, project=project, user=alice2)
        recipients = resolve_mentions_to_users(
            db_session,
            body="@alice please look",
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        assert recipients == set()

    def test_resolve_tokens_helper_short_circuits_empty_set(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # The split-out helper allows callers to pass an already-
        # extracted token set; an empty set must short-circuit to
        # ``set()`` with zero DB load (the edit path relies on this
        # when no NEW mentions exist post-edit).
        recipients = resolve_tokens_to_users(
            db_session,
            tokens=set(),
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        assert recipients == set()

    def test_resolve_tokens_helper_routes_through_resolver(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        bob = make_user(db_session, "bob@test.local", project=project)
        add_member(db_session, project=project, user=bob)
        # Pre-extracted tokens skip the regex.
        recipients = resolve_tokens_to_users(
            db_session,
            tokens={"bob"},
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        assert recipients == {bob.id}

    def test_ambiguous_token_does_not_block_unambiguous(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        alice1 = make_user(db_session, "alice@one.test", project=project)
        alice2 = make_user(db_session, "alice@two.test", project=project)
        bob = make_user(db_session, "bob@test.local", project=project)
        add_member(db_session, project=project, user=alice1)
        add_member(db_session, project=project, user=alice2)
        add_member(db_session, project=project, user=bob)
        recipients = resolve_mentions_to_users(
            db_session,
            body="@alice and @bob",
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        # ``@alice`` ambiguous, dropped; ``@bob`` unambiguous, fires.
        assert recipients == {bob.id}
