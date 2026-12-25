"""A classification change that only adds acceptable keys keeps records readable while it applies.

Approving a new version of a read classification rule used to raise the
refresh barrier for the whole project until the worker applied it, which hid
every record in production for 3.5 minutes. When the new version only widens
(scopes matched on any key gain alternatives), each record's current, stricter
requirement stays in force instead. Since migration 0888 every other edit also
leaves each record's committed requirement in force until the edit applies;
the widening flag still decides whether an apply waits for its input approval.
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.admin_writes import authorize_admin_transaction
from backend.modules.permissions.data_access.governance_rules import _awaits_input_approval
from backend.modules.permissions.data_access.rule_store import (
    create_rule,
    definition_of,
    get_rule,
    update_rule,
)
from backend.modules.permissions.data_access.rules import (
    AlternativeValues,
    ClassificationRule,
    ClassificationScope,
    FieldValues,
    RecordSelector,
    ScopeOption,
)
from backend.tests.integration.access.test_access_rules_engine import (
    _actor,
    _athlete,
    _classification,
    _direct_grant,
    _review_rule_inputs,
    _run,
    _visible,
)
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration

_ATHLETE = FieldValues(path=("properties", "athlete_id"))
_TEAM = FieldValues(path=("properties", "team"))
_SPORT = FieldValues(path=("properties", "sport"))


def _rule(*scopes: ClassificationScope, entity_type: str = "athlete", **overrides):
    return ClassificationRule(
        selector=RecordSelector(
            asset_kinds=frozenset({AssetKind.ENTITY}), entity_types=frozenset({entity_type})
        ),
        scopes=scopes,
        **overrides,
    )


def _scope(
    dimension: uuid.UUID,
    *options: tuple[FieldValues, ...],
    match: str = "any",
    option_match: str = "all",
):
    values = AlternativeValues(
        any_of=tuple(ScopeOption(all_of=o, match=option_match) for o in options)
    )
    return ClassificationScope(dimension_id=dimension, values=values, match=match)


def _simple(dimension: uuid.UUID, values: FieldValues) -> ClassificationScope:
    return ClassificationScope(dimension_id=dimension, values=values)


def _widens(session: Session, old: ClassificationRule, new: ClassificationRule) -> bool:
    return session.execute(
        text(
            "SELECT lodge_private.classification_widens(CAST(:old AS jsonb), CAST(:new AS jsonb))"
        ),
        {"old": json.dumps(definition_of(old)), "new": json.dumps(definition_of(new))},
    ).scalar_one()


D = uuid.UUID(int=7)


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        pytest.param(
            _rule(_scope(D, (_ATHLETE,))),
            _rule(_scope(D, (_ATHLETE,), (_TEAM,))),
            True,
            id="one-option-gains-another",
        ),
        pytest.param(
            # A single source passes on any one of its keys; as an option it needs all of them.
            _rule(_simple(D, _ATHLETE)),
            _rule(_scope(D, (_ATHLETE,), (_TEAM,))),
            False,
            id="single-source-to-alternatives-can-narrow",
        ),
        pytest.param(
            _rule(_simple(D, _ATHLETE)),
            _rule(_simple(D, _TEAM)),
            False,
            id="single-source-replaced",
        ),
        pytest.param(
            _rule(_scope(D, (_ATHLETE,), (_TEAM,))),
            _rule(_scope(D, (_ATHLETE,), (_TEAM,), (_SPORT,))),
            True,
            id="alternatives-gain-one-more",
        ),
        pytest.param(
            _rule(_simple(D, _ATHLETE)), _rule(_simple(D, _ATHLETE)), True, id="identical"
        ),
        pytest.param(
            _rule(_scope(D, (_ATHLETE,), (_TEAM,))),
            _rule(_scope(D, (_ATHLETE,))),
            False,
            id="alternative-removed",
        ),
        pytest.param(
            _rule(_scope(D, (_ATHLETE,), (_TEAM,))),
            _rule(_scope(D, (_ATHLETE,), (_SPORT,))),
            False,
            id="alternative-replaced",
        ),
        pytest.param(
            _rule(_scope(D, (_ATHLETE,))),
            _rule(_scope(D, (_ATHLETE, _TEAM), (_SPORT,))),
            False,
            id="option-gains-a-source-is-stricter",
        ),
        pytest.param(
            _rule(_scope(D, (_ATHLETE, _TEAM), option_match="any")),
            _rule(_scope(D, (_ATHLETE, _TEAM), (_SPORT,), option_match="any")),
            True,
            id="any-option-kept-while-another-is-added",
        ),
        pytest.param(
            _rule(_scope(D, (_ATHLETE, _TEAM))),
            _rule(_scope(D, (_ATHLETE, _TEAM), option_match="any")),
            False,
            id="option-match-change-is-not-treated-as-widening",
        ),
        pytest.param(
            _rule(_scope(D, (_ATHLETE,), match="all")),
            _rule(_scope(D, (_ATHLETE,), (_TEAM,), match="all")),
            False,
            id="match-all-scopes-never-widen",
        ),
        pytest.param(
            _rule(_scope(D, (_ATHLETE,))),
            _rule(_scope(D, (_ATHLETE,), (_TEAM,)), _scope(uuid.UUID(int=8), (_TEAM,))),
            False,
            id="scope-added",
        ),
        pytest.param(
            _rule(_scope(D, (_ATHLETE,))),
            _rule(_scope(uuid.UUID(int=8), (_ATHLETE,), (_TEAM,))),
            False,
            id="dimension-changed",
        ),
        pytest.param(
            _rule(_scope(D, (_ATHLETE,))),
            _rule(_scope(D, (_ATHLETE,), (_TEAM,)), operations=frozenset({"read"})),
            False,
            id="operations-changed",
        ),
        pytest.param(
            _rule(_scope(D, (_ATHLETE,))),
            _rule(_scope(D, (_ATHLETE,), (_TEAM,)), entity_type="coach"),
            False,
            id="selector-changed",
        ),
    ],
)
def test_only_added_alternatives_widen(
    owner_engine, old: ClassificationRule, new: ClassificationRule, expected: bool
) -> None:
    with Session(owner_engine) as session:
        assert _widens(session, old, new) is expected


def test_options_saved_before_match_existed_still_count_as_unchanged(owner_engine) -> None:
    old = definition_of(_rule(_scope(D, (_ATHLETE,))))
    for scope in old["scopes"]:
        for option in scope["values"]["any_of"]:
            del option["match"]
    new = definition_of(_rule(_scope(D, (_ATHLETE,), (_TEAM,))))
    with Session(owner_engine) as session:
        widens = session.execute(
            text(
                "SELECT lodge_private.classification_widens("
                "CAST(:old AS jsonb), CAST(:new AS jsonb))"
            ),
            {"old": json.dumps(old), "new": json.dumps(new)},
        ).scalar_one()
    assert widens is True


def _rule_with(f: AccessFixture, *options: tuple[FieldValues, ...]) -> ClassificationRule:
    return _classification(f, scopes=(_scope(f.dimension, *options),))


def _flag(session: Session, rule_id: uuid.UUID) -> bool:
    return session.execute(
        text("SELECT pending_widens FROM access_rules WHERE id=:r"), {"r": rule_id}
    ).scalar_one()


def _applied_rule(owner_engine, f: AccessFixture):
    with Session(owner_engine) as session:
        session.add_all([_athlete(f, "a1"), _athlete(f, "a2")])
        stored = create_rule(
            session, f.project, _actor(f), name="Athletes", rule=_rule_with(f, (_ATHLETE,))
        )
        _review_rule_inputs(session, f, stored.id)
        create_rule(session, f.project, _actor(f), name="Direct", rule=_direct_grant(f, "a1"))
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        stored = get_rule(session, f.project, stored.id)
        assert stored.applied_version == stored.version
        return stored


def _edit(owner_engine, f: AccessFixture, rule_id: uuid.UUID, **changes):
    with Session(owner_engine) as session:
        current = get_rule(session, f.project, rule_id)
        stored = update_rule(
            session, f.project, _actor(f), rule_id, expected_version=current.version, **changes
        )
        session.commit()
        return stored


def test_a_widening_edit_keeps_records_readable_until_it_applies(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    stored = _applied_rule(owner_engine, f)
    assert _visible(engine, f) == {"Athlete a1"}

    _edit(owner_engine, f, stored.id, rule=_rule_with(f, (_ATHLETE,), (_TEAM,)))

    with Session(owner_engine) as session:
        _review_rule_inputs(session, f, stored.id)
        session.commit()
        assert _flag(session, stored.id) is True
    assert _visible(engine, f) == {"Athlete a1"}

    _run(owner_engine)
    with Session(owner_engine) as session:
        applied = get_rule(session, f.project, stored.id)
        assert applied.applied_version == applied.version
        assert _flag(session, stored.id) is False
    assert _visible(engine, f) == {"Athlete a1"}


def test_a_stricter_edit_keeps_each_committed_requirement_until_it_applies(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    stored = _applied_rule(owner_engine, f)

    _edit(owner_engine, f, stored.id, rule=_rule_with(f, (_ATHLETE, _TEAM)))

    with Session(owner_engine) as session:
        assert _flag(session, stored.id) is False
    assert _visible(engine, f) == {"Athlete a1"}, "the project stays readable while it applies"

    with Session(owner_engine) as session:
        _review_rule_inputs(session, f, stored.id)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        applied = get_rule(session, f.project, stored.id)
        assert applied.applied_version == applied.version
    assert _visible(engine, f) == set(), "the stricter requirement is in force once applied"


def test_the_flag_follows_the_whole_chain_of_unapplied_edits(owner_engine, access_fixture):
    f = access_fixture
    stored = _applied_rule(owner_engine, f)

    _edit(owner_engine, f, stored.id, rule=_rule_with(f, (_ATHLETE,), (_TEAM,)))
    _edit(owner_engine, f, stored.id, rule=_rule_with(f, (_ATHLETE,), (_TEAM,), (_SPORT,)))
    with Session(owner_engine) as session:
        assert _flag(session, stored.id) is True

    # A stricter step anywhere in the chain stays strict even if later edits widen again.
    _edit(owner_engine, f, stored.id, rule=_rule_with(f, (_ATHLETE,), (_SPORT,)))
    with Session(owner_engine) as session:
        assert _flag(session, stored.id) is False
    _edit(owner_engine, f, stored.id, rule=_rule_with(f, (_ATHLETE,), (_SPORT,), (_TEAM,)))
    with Session(owner_engine) as session:
        assert _flag(session, stored.id) is False

    _run(owner_engine)
    _edit(owner_engine, f, stored.id, enabled=False)
    with Session(owner_engine) as session:
        assert _flag(session, stored.id) is False
    _run(owner_engine)
    _edit(owner_engine, f, stored.id, enabled=True)
    with Session(owner_engine) as session:
        assert _flag(session, stored.id) is False


def test_a_new_rule_and_a_reset_apply_are_never_treated_as_widening(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        stored = create_rule(
            session, f.project, _actor(f), name="New", rule=_rule_with(f, (_ATHLETE,))
        )
        session.commit()
        assert _flag(session, stored.id) is False
    stored = _edit(owner_engine, f, stored.id, rule=_rule_with(f, (_ATHLETE,), (_TEAM,)))
    with Session(owner_engine) as session:
        assert _flag(session, stored.id) is False

    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE access_rules SET pending_widens=true WHERE id=:r"), {"r": stored.id}
        )
        session.commit()
        assert _flag(session, stored.id) is False


def test_a_widening_apply_waits_for_its_input_approval_instead_of_holding_records(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    stored = _applied_rule(owner_engine, f)
    widened = _edit(owner_engine, f, stored.id, rule=_rule_with(f, (_ATHLETE,), (_TEAM,)))
    with Session(owner_engine) as session:
        _review_rule_inputs(session, f, stored.id)
        session.commit()
        assert _awaits_input_approval(session, widened) is True

    _run(owner_engine)

    with Session(owner_engine) as session:
        applied = get_rule(session, f.project, stored.id)
        assert applied.applied_version == applied.version
        assert _awaits_input_approval(session, applied) is False
        holds = session.execute(
            text("SELECT count(*) FROM lodge_private.access_record_holds WHERE project_id=:p"),
            {"p": f.project},
        ).scalar_one()
        assert holds == 0
    assert _visible(engine, f) == {"Athlete a1"}


def test_a_failed_input_approval_no_longer_blocks_the_apply(owner_engine, access_fixture):
    f = access_fixture
    stored = _applied_rule(owner_engine, f)
    widened = _edit(owner_engine, f, stored.id, rule=_rule_with(f, (_ATHLETE,), (_TEAM,)))
    with Session(owner_engine) as session:
        _review_rule_inputs(session, f, stored.id)
        session.execute(
            text(
                "UPDATE access_work SET status='failed',finished_at=now() "
                "WHERE project_id=:p AND kind='input_approve' AND status='queued'"
            ),
            {"p": f.project},
        )
        session.commit()
        assert _awaits_input_approval(session, widened) is False


def test_the_app_role_can_save_a_widening_edit(engine, owner_engine, access_fixture):
    """Rule edits run as the runtime role, which cannot use lodge_private itself."""
    f = access_fixture
    stored = _applied_rule(owner_engine, f)
    with owner_engine.begin() as connection:
        connection.execute(
            text("UPDATE users SET tenant_id=:t WHERE id=:id"),
            {"t": f.tenant, "id": f.principal.principal_id},
        )
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        authorize_admin_transaction(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            operation="read",
            targets=[str(f.project)],
        )
        update_rule(
            session,
            f.project,
            _actor(f),
            stored.id,
            expected_version=stored.version,
            rule=_rule_with(f, (_ATHLETE,), (_TEAM,)),
        )
        session.commit()
    with Session(owner_engine) as session:
        assert _flag(session, stored.id) is True
