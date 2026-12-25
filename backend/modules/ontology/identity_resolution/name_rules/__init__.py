"""Approved per-name resolution rules: report, store, and candidate lane."""

from backend.modules.ontology.identity_resolution.name_rules.name_rule_aliases import (
    AliasCandidates,
    alias_candidates,
)
from backend.modules.ontology.identity_resolution.name_rules.name_rule_lane import (
    _name_rule_candidates_from_db,
)
from backend.modules.ontology.identity_resolution.name_rules.name_rule_report import (
    name_group_report,
)
from backend.modules.ontology.identity_resolution.name_rules.name_rule_sql import (
    normalize_name,
    normalized_name_sql,
)
from backend.modules.ontology.identity_resolution.name_rules.name_rule_store import (
    InvalidNameRuleError,
    active_contract,
    apply_name_rules,
    name_rules_for,
    rule_names,
    stored_name_rules,
)

__all__ = [
    "AliasCandidates",
    "InvalidNameRuleError",
    "_name_rule_candidates_from_db",
    "active_contract",
    "alias_candidates",
    "apply_name_rules",
    "name_group_report",
    "name_rules_for",
    "rule_names",
    "stored_name_rules",
    "normalize_name",
    "normalized_name_sql",
]
