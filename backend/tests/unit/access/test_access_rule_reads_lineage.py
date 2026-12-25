"""Input approval reads lineage edges only for rules that follow a lineage step.

Finding a project's lineage edges walks every edge in the tenant (millions on a
busy tenant), so an approval for a rule that only follows entity relationships
must not pay for it.
"""

import uuid

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.rule_store import reads_lineage, watch_kinds
from backend.modules.permissions.data_access.rules import (
    AlternativeValues,
    ClassificationRule,
    ClassificationScope,
    ConstantValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
    RecordIdentity,
    RecordSelector,
    RelatedValues,
    RelationshipStep,
    ScopeOption,
)


def _grant(values) -> GrantRule:
    return GrantRule(
        selector=PrincipalSelector(source="linked_entity"),
        scopes=(GrantScope(dimension_id=uuid.uuid4(), values=values),),
    )


def _related(domain: str) -> RelatedValues:
    return RelatedValues(
        path=(RelationshipStep(domain=domain, relationship_type="manages", direction="outgoing"),),
        value=RecordIdentity(),
    )


def test_an_entity_relationship_path_does_not_read_lineage():
    rule = _grant(_related("entity"))

    assert reads_lineage(rule) is False
    assert watch_kinds(rule) == ["entity", "relationship"]


def test_a_lineage_step_reads_lineage_and_watches_every_kind():
    rule = _grant(_related("lineage"))

    assert reads_lineage(rule) is True
    assert "entity" in watch_kinds(rule) and len(watch_kinds(rule)) > 2


def test_constant_keys_never_read_lineage():
    assert reads_lineage(_grant(ConstantValues(values=("everyone",)))) is False


def _classification(*options: ScopeOption) -> ClassificationRule:
    return ClassificationRule(
        selector=RecordSelector(asset_kinds=frozenset({AssetKind.ENTITY})),
        scopes=(
            ClassificationScope(
                dimension_id=uuid.uuid4(), values=AlternativeValues(any_of=options)
            ),
        ),
    )


def test_a_lineage_step_inside_an_alternative_is_found():
    everyone = ScopeOption(all_of=(ConstantValues(values=("everyone",)),))

    assert (
        reads_lineage(_classification(everyone, ScopeOption(all_of=(RecordIdentity(),)))) is False
    )
    assert reads_lineage(_classification(everyone, ScopeOption(all_of=(_related("lineage"),))))
