"""Apply classification rules to records: the worker side of "who sees this record".

Each rule contributes its own requirement to each record it matches, under its
own id, so the explanation names the rule and withdrawing a rule withdraws only
its part. A record that has just been created is held back from everyone until it
has been classified, so a new athlete never shows before their keys exist.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.classification_instances import (
    project_effects,
    replace_effects,
)
from backend.modules.permissions.data_access.evaluation import (
    ClassificationResult,
    Record,
    TraversalBudget,
    classify_record,
    predicate_matches,
)
from backend.modules.permissions.data_access.key_resolver import KeyResolver
from backend.modules.permissions.data_access.property_values import withdraw_rule_properties
from backend.modules.permissions.data_access.record_source import (
    RelatedLoader,
    UntrustedAccessInput,
    record_id,
    selected_record_ids,
)
from backend.modules.permissions.data_access.rule_store import (
    StoredRule,
    _expressions,
    list_rules,
    related_paths,
)
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    IdentifierValues,
    RelatedValues,
)
from backend.modules.permissions.data_access.tuples import combine_requirements

TRAVERSAL_BUDGET = 200_000


def enabled_classification_rules(session: Session, project_id: uuid.UUID) -> list[StoredRule]:
    return [
        rule
        for rule in list_rules(session, project_id)
        if rule.enabled
        and isinstance(rule.rule, ClassificationRule)
        and rule.rule.target == "record"
    ]


def classify_batch(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    records: Sequence[Record],
    rules: Iterable[StoredRule],
    resolve_keys: KeyResolver,
    *,
    release_pending: bool,
) -> dict[uuid.UUID, int]:
    """Set every rule's contribution for each record in the batch; returns match counts.

    `release_pending` lifts the hold on new records. Only a pass that applied every
    enabled rule to them may do so.
    """
    from backend.modules.permissions.data_access.identifier_facts import with_identifier_facts

    rules = tuple(rules)
    matched: dict[uuid.UUID, int] = {}
    blocked: set[uuid.UUID] = set()
    position = {record_id(record): index for index, record in enumerate(records)}
    prior = _prior_classifications(session, project_id, kind, list(position), [s.id for s in rules])
    # Records a rule classified before keep that classification while their
    # inputs wait for a current approval, so they stay visible under it.
    keeps = _keeps_prior_classification(
        session, project_id, kind, list(position), [s.id for s in rules]
    )
    for stored in rules:
        rule = stored.rule
        assert isinstance(rule, ClassificationRule)
        if rule.target != "record" or kind not in rule.selector.asset_kinds:
            continue
        from backend.modules.permissions.data_access.input_approvals import (
            approval_admitter,
            input_review_required,
        )

        admit_inputs = approval_admitter(session, stored)
        admit_earlier = approval_admitter(session, stored, earlier=True)

        def admit(input_kind: str, inputs: Sequence[Record]) -> list[Record]:
            return admit_inputs(input_kind, [dict(row) for row in inputs])

        def admit_reviewed_before(input_kind: str, inputs: Sequence[Record]) -> list[Record]:
            return admit_earlier(input_kind, [dict(row) for row in inputs])

        # The worker loads the persisted primary key itself. An exact ID
        # selection is configuration, while mutable content still needs review
        # even when its predicate currently evaluates to false.
        needs_review = input_review_required(rule)
        # An id selection reaches only the named records; look them up instead
        # of testing every record in the batch against it.
        selected = selected_record_ids(rule.selector.conditions)
        pool = (
            records
            if selected is None
            else [records[position[i]] for i in selected if i in position]
        )
        candidates = [
            record
            for record in pool
            if (
                not rule.selector.entity_types
                or (record.get("entity_type") or record.get("relationship_type"))
                in rule.selector.entity_types
            )
            and all(
                predicate_matches(record, condition)
                for condition in rule.selector.conditions
                if condition.path == ("id",)
            )
        ]
        candidate_ids = {record_id(record) for record in candidates}
        # A record outside the selector's type and id evaluates open. Unless
        # this rule already contributed to it or holds it, there is nothing to
        # replace or release, so the rule skips it entirely.
        records_for_rule = [
            records[index]
            for index in sorted(
                position[identifier]
                for identifier in candidate_ids | prior.get(stored.id, set())
                if identifier in position
            )
        ]
        if not records_for_rule:
            continue
        trusted = (
            {record_id(record) for record in admit(kind.value, candidates)}
            if needs_review
            else set()
        )
        related = RelatedLoader(
            session, project_id, records_for_rule, admit=admit, strict_admission=True
        )
        context_sensitive = any(
            isinstance(expression, (RelatedValues, IdentifierValues))
            for expression in _expressions(rule)
        )
        contexts = {}
        if context_sensitive:
            from backend.modules.permissions.data_access.branch_records import evaluation_records

            contexts = evaluation_records(session, project_id, kind, candidates)
            loaded = with_identifier_facts(
                session,
                project_id,
                kind,
                [view for views in contexts.values() for view in views],
                [rule],
            )
            contexts = {identifier: [] for identifier in contexts}
            for view in loaded:
                contexts[record_id(view)].append(view)
        paths = related_paths([rule])
        evaluated_views = [
            view
            for record in records_for_rule
            for view in contexts.get(record_id(record), [record])
        ]
        related.warm(evaluated_views, paths, limit=TRAVERSAL_BUDGET)
        reviewed_before: RelatedLoader | None = None

        def inputs_unchanged(record: Record, views: list[Record]) -> bool:
            """Whether an earlier approval reviewed every input as it is now."""
            nonlocal reviewed_before
            if not views:
                return False
            if needs_review and record_id(record) in candidate_ids:
                if not admit_reviewed_before(kind.value, [record]):
                    return False
            if reviewed_before is None:
                reviewed_before = RelatedLoader(
                    session,
                    project_id,
                    records_for_rule,
                    admit=admit_reviewed_before,
                    strict_admission=True,
                )
                reviewed_before.warm(evaluated_views, paths, limit=TRAVERSAL_BUDGET)
            try:
                _evaluate(rule, kind, views, resolve_keys, reviewed_before)
            except UntrustedAccessInput:
                return False
            return True

        changed: set[uuid.UUID] = set()
        held_by: dict[uuid.UUID, Sequence[Record]] = {}
        for record in records_for_rule:
            identifier = record_id(record)
            views = contexts.get(identifier, [record])
            try:
                if needs_review and identifier in candidate_ids and identifier not in trusted:
                    raise UntrustedAccessInput(
                        "The record has not completed access review", [record]
                    )
                if not views:
                    raise UntrustedAccessInput("The record's retained branch views are unavailable")
                evaluated = _evaluate(rule, kind, views, resolve_keys, related)
            except UntrustedAccessInput as untrusted:
                # Only the approval's currency is missing: the record keeps the
                # classification those same inputs produced, and stays visible.
                if identifier in keeps.get(stored.id, ()) and inputs_unchanged(record, views):
                    continue
                blocked.add(identifier)
                session.execute(
                    text("SELECT lodge_private.hold_rule_access_record(:p,:kind,:id,:rule)"),
                    {"p": project_id, "kind": kind.value, "id": identifier, "rule": stored.id},
                )
                held_by[identifier] = untrusted.inputs
                continue
            replaced = replace_effects(
                session, project_id, kind, identifier, stored.id, rule.operations, evaluated
            )
            # Reprojecting rewrites the record's requirement, field values and
            # history; an unchanged result leaves all three as they already are.
            if replaced.changed:
                changed.add(replaced.logical)
            if not evaluated.record.is_open or evaluated.properties:
                matched[record_id(record)] = matched.get(record_id(record), 0) + 1
            clear_pending(session, project_id, kind, [identifier], rule_id=stored.id)
        note_hold_sources(session, project_id, kind, stored.id, held_by)
        for logical in sorted(changed):
            project_effects(session, project_id, kind, logical, stored.id)
    if release_pending:
        clear_pending(
            session,
            project_id,
            kind,
            [record_id(record) for record in records if record_id(record) not in blocked],
        )
    return matched


def _evaluate(
    rule: ClassificationRule,
    kind: AssetKind,
    views: Sequence[Record],
    resolve_keys: KeyResolver,
    related: RelatedLoader,
) -> ClassificationResult:
    """One rule's result for a record, combined across its branch views."""
    budget = TraversalBudget(TRAVERSAL_BUDGET)
    results = [
        classify_record(
            [rule],
            kind,
            view,
            resolve_keys=resolve_keys,
            related=related,
            budget=budget,
            operation=None,
        )
        for view in views
    ]
    return ClassificationResult(
        combine_requirements(result.record for result in results),
        {
            name: combine_requirements(
                result.properties[name] for result in results if name in result.properties
            )
            for name in {name for result in results for name in result.properties}
        },
    )


def _keeps_prior_classification(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    ids: Sequence[uuid.UUID],
    rule_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, set[uuid.UUID]]:
    """Per rule, the records that may keep its earlier classification while unapproved.

    An effect row records a restricting result; an evidence row records that
    approved inputs were classified, open results included. A record with a hold
    in force is excluded: withdrawing an approval places none, so the hold marks
    a write that changed what the rule reads, and its new values must not show
    under the old classification.
    """
    if not ids or not rule_ids:
        return {}
    rows = session.execute(
        text(
            "SELECT rule_id,instance_id FROM lodge_private.classification_instance_effects "
            "WHERE project_id=:p AND target_kind=:kind AND rule_id=ANY(:rules) "
            "AND instance_id=ANY(:ids) "
            "UNION SELECT rule_id,target_id FROM lodge_private.access_input_evidence "
            "WHERE project_id=:p AND target_kind=:kind AND rule_id=ANY(:rules) "
            "AND target_id=ANY(:ids) "
            "EXCEPT SELECT rule_id,coalesce(nullif(instance_id,CAST(:none AS uuid)),target_id) "
            "FROM lodge_private.access_record_holds "
            "WHERE project_id=:p AND source_kind='rule' AND target_kind=:kind "
            "AND rule_id=ANY(:rules) AND (instance_id=ANY(:ids) OR "
            "(instance_id=CAST(:none AS uuid) AND target_id=ANY(:ids)))"
        ),
        {
            "p": project_id,
            "kind": kind.value,
            "rules": list(rule_ids),
            "ids": list(ids),
            "none": "00000000-0000-0000-0000-000000000000",
        },
    )
    before: dict[uuid.UUID, set[uuid.UUID]] = {}
    for rule, record in rows:
        before.setdefault(rule, set()).add(record)
    return before


def _prior_classifications(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    ids: Sequence[uuid.UUID],
    rule_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, set[uuid.UUID]]:
    """Per rule, the records with an effect to replace or a hold to release."""
    if not ids:
        return {}
    # Holds without an instance are keyed by target, as clear_pending reads them.
    rows = session.execute(
        text(
            "SELECT rule_id,instance_id FROM lodge_private.classification_instance_effects "
            "WHERE project_id=:p AND target_kind=:kind AND rule_id=ANY(:rules) "
            "AND instance_id=ANY(:ids) "
            "UNION SELECT rule_id,coalesce(nullif(instance_id,CAST(:none AS uuid)),target_id) "
            "FROM lodge_private.access_record_holds "
            "WHERE project_id=:p AND source_kind='rule' AND target_kind=:kind "
            "AND rule_id=ANY(:rules) AND (instance_id=ANY(:ids) OR "
            "(instance_id=CAST(:none AS uuid) AND target_id=ANY(:ids)))"
        ),
        {
            "p": project_id,
            "kind": kind.value,
            "rules": list(rule_ids),
            "ids": list(ids),
            "none": "00000000-0000-0000-0000-000000000000",
        },
    )
    prior: dict[uuid.UUID, set[uuid.UUID]] = {}
    for rule, record in rows:
        prior.setdefault(rule, set()).add(record)
    return prior


# A hold whose unreviewed input was written in Lodge rather than by a sheet.
EDITED_IN_LODGE = uuid.UUID(int=0)


def _input_sheets(item: Record) -> list[object]:
    """The sheets that wrote one input; a relationship may come from several."""
    return list(item.get("source_mapping_ids") or ()) or [
        item.get("source_mapping_id") or EDITED_IN_LODGE
    ]


def note_hold_sources(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    rule_id: uuid.UUID,
    held_by: Mapping[uuid.UUID, Sequence[Record]],
) -> None:
    """Remember which sheets wrote the unreviewed inputs that hold each record.

    Confirming those sheets is what releases a record, so the people who can
    do it are told which ones, by name. An input no sheet wrote was edited in
    Lodge. ``held_by`` maps each held record to its unreviewed inputs; one
    pass writes them all in two statements.
    """
    if not held_by:
        return
    pairs = sorted(
        {
            (str(identifier), str(sheet))
            for identifier, inputs in held_by.items()
            for item in inputs
            for sheet in _input_sheets(item)
        }
    )
    params = {"p": project_id, "kind": kind.value, "rule": rule_id}
    session.execute(
        text(
            "DELETE FROM lodge_private.access_hold_sources WHERE project_id=:p "
            "AND rule_id=:rule AND target_kind=:kind "
            "AND instance_id=ANY(CAST(:ids AS uuid[]))"
        ),
        {**params, "ids": [str(identifier) for identifier in held_by]},
    )
    if pairs:
        session.execute(
            text(
                "INSERT INTO lodge_private.access_hold_sources"
                "(project_id,rule_id,target_kind,instance_id,mapping_id) "
                "SELECT :p,:rule,:kind,source.instance_id,source.mapping_id FROM "
                "unnest(CAST(:ids AS uuid[]),CAST(:sources AS uuid[])) "
                "AS source(instance_id,mapping_id)"
            ),
            {
                **params,
                "ids": [identifier for identifier, _ in pairs],
                "sources": [source for _, source in pairs],
            },
        )


def clear_pending(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    ids: Sequence[uuid.UUID],
    *,
    rule_id: uuid.UUID | None = None,
) -> None:
    """Release records that were held back until classified."""
    session.execute(
        text(
            "DELETE FROM lodge_private.access_record_holds WHERE project_id = :project "
            "AND source_kind='rule' "
            "AND target_kind = :kind AND (instance_id=ANY(:ids) OR "
            "(instance_id='00000000-0000-0000-0000-000000000000'::uuid AND target_id=ANY(:ids))) "
            "AND (CAST(:rule AS uuid) IS NULL OR rule_id=CAST(:rule AS uuid))"
        ),
        {"project": project_id, "kind": kind.value, "ids": list(ids), "rule": rule_id},
    )
    session.execute(
        text(
            "DELETE FROM lodge_private.access_hold_sources WHERE project_id=:project "
            "AND target_kind=:kind AND instance_id=ANY(:ids) "
            "AND (CAST(:rule AS uuid) IS NULL OR rule_id=CAST(:rule AS uuid))"
        ),
        {"project": project_id, "kind": kind.value, "ids": list(ids), "rule": rule_id},
    )


def withdraw_rule(session: Session, project_id: uuid.UUID, rule_id: uuid.UUID) -> int:
    """Remove everything a rule contributed; returns the targets recomputed."""
    from backend.modules.permissions.data_access.contributions import replace_source_contributions

    session.execute(
        text(
            "DELETE FROM lodge_private.classification_instance_effects "
            "WHERE project_id=:p AND rule_id=:r"
        ),
        {"p": project_id, "r": rule_id},
    )
    properties = withdraw_rule_properties(session, project_id, rule_id)
    operations = session.execute(
        text(
            "DELETE FROM lodge_private.operation_rule_contributions "
            "WHERE project_id=:project AND source_kind='rule' AND source_id=:rule "
            "RETURNING target_kind,target_id"
        ),
        {"project": project_id, "rule": rule_id},
    ).all()
    records = replace_source_contributions(
        session, project_id, source_kind="rule", source_id=rule_id, contributions=()
    )
    session.execute(
        text(
            "DELETE FROM lodge_private.access_record_holds WHERE project_id=:p "
            "AND source_kind='rule' AND rule_id=:r"
        ),
        {"p": project_id, "r": rule_id},
    )
    return properties + records + len(set(operations))


def rule_targets(
    session: Session, project_id: uuid.UUID, rule_id: uuid.UUID
) -> set[tuple[str, uuid.UUID]]:
    rows = session.execute(
        text(
            "SELECT target_kind, target_id FROM access_requirement_contributions "
            "WHERE project_id = :project AND source_kind = 'rule' AND source_id = :rule "
            "UNION SELECT target_kind, target_id FROM lodge_private.property_rule_contributions "
            "WHERE project_id = :project AND rule_id = :rule"
            " UNION SELECT target_kind,target_id FROM lodge_private.operation_rule_contributions "
            "WHERE project_id=:project AND source_kind='rule' AND source_id=:rule"
            " UNION SELECT target_kind,target_id FROM lodge_private.access_record_holds "
            "WHERE project_id=:project AND source_kind='rule' AND rule_id=:rule"
            " UNION SELECT target_kind,logical_asset_id "
            "FROM lodge_private.classification_instance_effects "
            "WHERE project_id=:project AND rule_id=:rule"
        ),
        {"project": project_id, "rule": rule_id},
    )
    return {(kind, identifier) for kind, identifier in rows}
