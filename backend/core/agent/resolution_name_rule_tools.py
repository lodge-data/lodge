"""Agent tools for approved per-name resolution rules.

Entity resolution asks the adjudicator about every pair a blocking lane
produces, and that set is quadratic in the size of each duplicate-name group.
The most frequent names therefore consume most of the budget while being the
least ambiguous: on an archive corpus "CIA" and "Central Intelligence Agency" alone
account for 18% of all pairs, and the answer never changes.

The agent is the right place to triage that, because deciding it needs corpus
knowledge rather than statistics: "KUBARK" and "JMWAVE" are CIA cryptonyms and
merge cleanly, while "Headquarters" is frequent precisely BECAUSE it denotes a
different organisation in every document. A frequency threshold cannot tell
those apart; a reader can.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from sqlmodel import col, select

from backend.core.agent._citation_refs import ASSET_REFS_SCHEMA, parse_asset_refs
from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.project_capabilities import require_project_capabilities
from backend.core.agent.provenance import (
    provenance_marker,
    record_agent_action,
    record_asset_ref_citations,
)
from backend.core.auth.base import AuthUser
from backend.core.authz.capabilities import Capability
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_NAME_RULE_DECISIONS,
    RESOLUTION_NAME_RULE_SAME_ENTITY,
)
from backend.models.projects.projects import Project
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.modules.assets import AssetKind
from backend.modules.lineage.service import UnknownCitationEdgeTypeError
from backend.modules.ontology.identity_resolution.name_rules import (
    InvalidNameRuleError,
    active_contract,
    alias_candidates,
    apply_name_rules,
    name_group_report,
    name_rules_for,
    stored_name_rules,
)
from backend.modules.permissions.data_access.shared_reads import unrestricted_project_access

# Bounded so the report stays a decision aid inside a prompt rather than a data
# dump; the totals it reports are over ALL groups, not just the listed ones.
_DEFAULT_REPORT_LIMIT = 25
_MAX_REPORT_LIMIT = 100
_MAX_RULES_PER_CALL = 50

#: Citation verb recorded for a name rule's evidence: "this asset I read backs
#: the judgement that these names do (or do not) denote one thing".
_EVIDENCE_EDGE_TYPE = "evidence_for"

#: One canonical example of the evidence shape, reused by the schema text and
#: every rejection message so the agent always sees the exact payload to send.
_EVIDENCE_EXAMPLE = (
    '[{"kind": "entity", "id": "<uuid of an entity whose context you read>"}, '
    '{"kind": "document", "id": "<uuid of a document you read it in>"}]'
)

_MISSING_EVIDENCE_ERROR = (
    "apply_resolution_name_rules requires source_refs: the records you "
    "actually read this run to judge the name. For a name rule that is the "
    "entity records carrying the name (their context summaries are what tell "
    "'CIA' apart from 'Headquarters') and the documents you inspected them "
    'in. Each ref is {"kind": "<entity|document|datatable|file>", "id": '
    '"<asset uuid>"}. Example: '
    f"{_EVIDENCE_EXAMPLE}. No rule was applied."
)

_UNRESOLVED_EVIDENCE_ERROR = (
    "apply_resolution_name_rules could not resolve any source_refs entry to a "
    "real asset in this project, so the rules were NOT applied. Cite the exact "
    "kind and id of records you retrieved this run (query_ontology results, "
    f"document hits), for example {_EVIDENCE_EXAMPLE}."
)


def _require_capabilities(
    session: Any,
    project_id: uuid.UUID,
    auth_user: AuthUser | None,
    *,
    required: tuple[Capability, ...],
    action: str,
) -> None:
    """Gate a name-rule call on the capabilities it actually needs.

    Set membership, not a rank comparison, for the reason the policy engine
    gave up ranks: no integer expresses "may read the name report but may not
    change how records are matched", so an engagement could not grant one
    without the other.

    The names come from the identity-resolution surface the HTTP routes are
    gated on, because a name rule IS resolution configuration: it
    declares that two spellings denote one thing, and the resolution run obeys
    it without asking the adjudicator.

    - The report reads which names cluster and how often, over the caller's own
      entities, so it takes ``ontology.identity_resolution.read`` co-gated with
      ``ontology.data.read``. The co-gate is the rule applied to every
      payload-bearing resolution read: the groups carry entity names, so
      holding only the resolution capability must not become a way to read
      entity data.
    - Applying rules takes ``ontology.identity_resolution.configure``, the
      govern-grade capability whose catalog description is exactly what a name
      rule does: "Change how records are matched into a single entity."

    Population is preserved against the role ladder this replaces. The report's
    two capabilities are both read grade, so every built-in role holds them,
    which is what ``viewer`` admitted. ``configure`` is govern grade, held only
    by ``admin`` -- and an ``editor``-gated route is admin-only in practice
    anyway, since ``storage_project_role`` collapses ordinary members to the
    stored role ``viewer`` (see ``test_route_population_lock_contract``).

    The AuthUser is checked BEFORE the capabilities, not after: the resolver
    only compares tenants when it is handed an AuthUser, so authorization
    evaluated from a bare user id would skip the tenant predicate entirely.
    """

    # Delegates to the shared agent front door rather than resolving here. Two
    # things this used to get wrong on its own: it validated no capability name,
    # so a typo failed closed and read as a permissions bug; and it named the
    # capability in the refusal, handing an agent the internal vocabulary that
    # every other tool deliberately withholds.
    require_project_capabilities(
        session,
        project_id,
        auth_user,
        *(str(capability) for capability in required),
        action=action,
    )


def _project_tenant(session: Any, project_id: uuid.UUID) -> uuid.UUID | None:
    """The project's own tenant.

    Passing None instead would not mean "any tenant": the scoping predicates
    read it as "the NULL-tenant rows", so a tenanted project would silently
    report no duplicate names and refuse every rule.
    """

    project = session.get(Project, project_id)
    return project.tenant_id if project else None


class ResolutionNameRuleReportTool(Tool):
    """Rank duplicate name groups by the adjudication they would cost."""

    def __init__(
        self,
        session_factory: Any,
        project_id: uuid.UUID,
        *,
        auth_user: AuthUser | None = None,
    ):
        self._session_factory = session_factory
        self._project_id = project_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "get_resolution_name_rule_report"

    def is_read_only(self) -> bool:
        return True

    def schema(self) -> dict:
        return {
            "name": "get_resolution_name_rule_report",
            "description": (
                "Duplicate canonical-name groups for one entity type, ranked by "
                "how many adjudicator comparisons each one costs. Call this "
                "BEFORE running entity resolution on a large type, to find name "
                "groups that can be settled by rule instead of by the model. "
                "Each group reports `pairwise` (comparisons today), `spanning` "
                "(links a rule would need instead), `cumulative_share`, and "
                "sample contexts so you can judge whether the name denotes ONE "
                "thing. Frequency alone is not evidence: a generic name like "
                "'Headquarters' is frequent because it refers to a DIFFERENT "
                "organisation in each document, and must not be ruled. "
                "ALWAYS call this before starting entity resolution, and review "
                "`alias_families` as well as the groups: those are DIFFERENT "
                "names that may denote one entity ('CIA' / 'Central Intelligence "
                "Agency'), which no per-name rule can express and which the "
                "adjudicator gets wrong -- it reads an acronym as a PART of the "
                "thing it abbreviates. Propose the sound ones as aliases."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "entity_type_name": {
                        "type": "string",
                        "description": "Entity type to report on, e.g. 'organization'.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": (
                            f"Groups to list, 1-{_MAX_REPORT_LIMIT} "
                            f"(default {_DEFAULT_REPORT_LIMIT})."
                        ),
                    },
                },
                "required": ["entity_type_name"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        return await asyncio.to_thread(self._execute_sync, tool_input)

    def _execute_sync(self, tool_input: dict) -> dict[str, Any]:
        entity_type = str(tool_input.get("entity_type_name") or "").strip().lower()
        if not entity_type:
            return {"error": "entity_type_name is required"}
        limit = int(tool_input.get("limit") or _DEFAULT_REPORT_LIMIT)
        limit = max(1, min(limit, _MAX_REPORT_LIMIT))
        with self._session_factory() as session:
            _require_capabilities(
                session,
                self._project_id,
                self._auth_user,
                required=(
                    Capability.ONTOLOGY_DATA_READ,
                    Capability.ONTOLOGY_IDENTITY_RESOLUTION_READ,
                ),
                action="read the resolution name-rule report",
            )
            # The report groups names, aliases and context excerpts across every
            # record of the type, so it is served only to a person no record or
            # field of the project is restricted from, for any operation.
            if not unrestricted_project_access(session, self._project_id):
                return {
                    "error": (
                        "The name-rule report is available only to people who can read "
                        "every record in this project."
                    )
                }
            tenant_id = _project_tenant(session, self._project_id)
            contract = active_contract(
                session,
                tenant_id=tenant_id,
                project_id=self._project_id,
                entity_type_name=entity_type,
            )
            rules = name_rules_for(contract)
            report = name_group_report(
                session,
                tenant_id=tenant_id,
                project_id=self._project_id,
                entity_type_name=entity_type,
                limit=limit,
                rules=rules,
            )
            candidates = alias_candidates(
                session,
                tenant_id=tenant_id,
                project_id=self._project_id,
                entity_type_name=entity_type,
            )
            # The listed families are bounded like the listed groups are, and
            # the scan summary says how many exist, so a truncated list reads
            # as "there are more" instead of "there are no more".
            report["alias_families"] = candidates.families[:limit]
            report["alias_family_scan"] = candidates.scan_summary(
                families_listed=len(candidates.families[:limit])
            )
            # One entry per rule, the way the HTTP report does it. ``rules`` is
            # keyed by every name a rule covers, so an alias rule appears in it
            # once per covered name and listing its values would report that
            # rule two or three times over.
            report["existing_rules"] = stored_name_rules(contract)
            report["contract_version"] = contract.version if contract else None
        return report


class ApplyResolutionNameRulesTool(Tool):
    """Record name rules the agent has judged, with a reason for each."""

    def __init__(
        self,
        session_factory: Any,
        project_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
        auth_user: AuthUser | None = None,
    ):
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "apply_resolution_name_rules"

    def is_read_only(self) -> bool:
        return False

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return "ontology_write"

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        """Separate the merging rules from the refusals.

        The two decisions are not equally consequential. ``adjudicate``
        only records a judgement, but ``same_entity`` collapses every
        record sharing that name on the next run, and an alias widens
        that to several names at once. An operator approving this needs
        to see which names actually merge and how far each one reaches,
        so the merging rules are named individually and the refusals are
        summarised as a count.
        """
        entity_type = str(tool_input.get("entity_type_name") or "?").strip().lower()
        rules = tool_input.get("rules")
        rules = rules if isinstance(rules, list) else []

        merging: list[str] = []
        refusing = 0
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            name = str(rule.get("name") or "").strip()
            if rule.get("decision") != RESOLUTION_NAME_RULE_SAME_ENTITY:
                refusing += 1
                continue
            aliases = [
                str(alias).strip() for alias in (rule.get("aliases") or []) if str(alias).strip()
            ]
            merging.append(f"{name} + {', '.join(aliases)}" if aliases else name)

        details = [(f"merge {index}", entry) for index, entry in enumerate(merging, start=1)]
        if refusing:
            details.append(("send to adjudicator", f"{refusing} name(s)"))

        return ToolPreview(
            summary=(
                f"Rule {len(merging)} name(s) as one entity and refuse {refusing} "
                f"on {entity_type}; merges apply on the next resolution run"
            ),
            subject=f"{entity_type} resolution contract name rules",
            details=details,
            # The rule itself is a new contract version and can be reverted,
            # but the merges it licenses on the next run collapse entities.
            reversible=not merging,
        )

    def schema(self) -> dict:
        return {
            "name": "apply_resolution_name_rules",
            "description": (
                "Record decisions about canonical names before a resolution run. "
                "`same_entity` means every record with that name in that type is "
                "the same thing: the group merges deterministically and the model "
                "is never asked, which is the point. `adjudicate` records the "
                "opposite judgement for a name that looks mergeable but is not "
                "(generic terms like 'Headquarters'), so the report stops "
                "proposing it. Only rule a name you can justify from the sample "
                "contexts; a wrong `same_entity` collapses distinct organisations "
                "into one and every later answer inherits that. Give a `note` "
                "stating the evidence."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "entity_type_name": {"type": "string"},
                    "rules": {
                        "type": "array",
                        "description": f"Up to {_MAX_RULES_PER_CALL} decisions.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {
                                    "type": "string",
                                    "description": "Canonical name as shown in the report.",
                                },
                                "decision": {
                                    "type": "string",
                                    "enum": list(RESOLUTION_NAME_RULE_DECISIONS),
                                },
                                "note": {
                                    "type": "string",
                                    "description": "Why, in one line, citing the evidence.",
                                },
                                "aliases": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                    "description": (
                                        "Other names for the SAME entity, e.g. "
                                        "'Central Intelligence Agency' and the cryptonym "
                                        "'KUBARK' alongside 'CIA'. Without this each "
                                        "spelling stays a separate entity. Do NOT list a "
                                        "part or a station here: JMWAVE sits INSIDE the "
                                        "CIA, so it is containment, not an alias."
                                    ),
                                },
                            },
                            "required": ["name", "decision"],
                        },
                    },
                    "source_refs": {
                        **ASSET_REFS_SCHEMA,
                        "minItems": 1,
                        "description": (
                            "REQUIRED evidence for these rules: the records you "
                            "actually retrieved this run to judge the names. For a "
                            "name rule that means (a) the entity records carrying "
                            "the name, whose context you read to decide the name "
                            "denotes ONE thing, and (b) the documents you read that "
                            "context in. Cite the report you called first as the "
                            "entity refs it ranked, not as a ref of its own -- "
                            "get_resolution_name_rule_report is a read, not an "
                            "asset. Each ref is "
                            '{"kind": "<entity|document|datatable|file>", "id": '
                            '"<asset uuid>"} with optional "edge_type" (citation '
                            'verb, default "evidence_for") and "locator" (sub-asset '
                            "position). Every ref must name an asset that exists in "
                            "this project; a call whose refs resolve to nothing is "
                            "rejected and applies no rule. Example: "
                            f"{_EVIDENCE_EXAMPLE}"
                        ),
                    },
                },
                "required": ["entity_type_name", "rules", "source_refs"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        return await asyncio.to_thread(self._execute_sync, tool_input)

    def _execute_sync(self, tool_input: dict) -> dict[str, Any]:
        entity_type = str(tool_input.get("entity_type_name") or "").strip().lower()
        if not entity_type:
            return {"error": "entity_type_name is required"}
        rules = tool_input.get("rules") or []
        if not isinstance(rules, list) or not rules:
            return {"error": "rules must be a non-empty array"}
        if len(rules) > _MAX_RULES_PER_CALL:
            return {
                "error": (
                    f"{len(rules)} rules exceeds the {_MAX_RULES_PER_CALL} per-call "
                    "limit; split the call"
                )
            }
        source_refs = tool_input.get("source_refs")
        source_refs = source_refs if isinstance(source_refs, list) else []
        if not parse_asset_refs(source_refs, default_edge_type=_EVIDENCE_EDGE_TYPE):
            return {"error": _MISSING_EVIDENCE_ERROR, "applied_count": 0}
        context = self._invocation_context
        if context is None or context.conversation_id is None:
            # A contract version minted with no conversation to attribute it to
            # cannot be explained afterwards, and the loop would reject it as
            # unprovenanced anyway. Refuse before writing.
            return {
                "error": (
                    "apply_resolution_name_rules ran without an agent "
                    "conversation context, so the new contract version could "
                    "not be recorded as provenance. No rule was applied."
                ),
                "applied_count": 0,
            }

        with self._session_factory() as session:
            # A new contract version changes how records are matched, which the
            # catalog grades as govern; the HTTP route now names the same
            # capability, so the human and agent paths agree. The approval prompt
            # is human consent, not authorization.
            _require_capabilities(
                session,
                self._project_id,
                self._auth_user,
                required=(Capability.ONTOLOGY_IDENTITY_RESOLUTION_CONFIGURE,),
                action="apply resolution name rules",
            )
            tenant_id = _project_tenant(session, self._project_id)
            workspace = _ontology_workspace(session, self._project_id)
            if workspace is None:
                # Name rules are Ontology Studio policy, and the studio
                # workspace is the asset the lineage graph hangs them off.
                # Without one there is nothing to attribute the new contract
                # version to, so refuse instead of writing unprovenanced policy.
                return {
                    "error": (
                        "this project has no Data Map workspace, so the "
                        "name-rule change has nowhere to record its provenance. "
                        "Open or create the project's ontology workspace "
                        "(control_ontology_workspace) and call this again. No "
                        "rule was applied."
                    ),
                    "applied_count": 0,
                }
            try:
                # One batch, one contract version. Rules are contract policy,
                # so approving twelve names must not mint twelve versions.
                contract, applied = apply_name_rules(
                    session,
                    tenant_id=tenant_id,
                    project_id=self._project_id,
                    entity_type_name=entity_type,
                    changes=[
                        {
                            "name": str((entry or {}).get("name") or "").strip(),
                            "decision": (entry or {}).get("decision"),
                            "note": (entry or {}).get("note"),
                            "aliases": (entry or {}).get("aliases"),
                        }
                        for entry in rules
                    ],
                    approved_by=self._user_id,
                    approved_via="agent",
                )
            except InvalidNameRuleError as exc:
                # Validated as a batch: a half-applied version would leave the
                # contract in a state nobody approved.
                return {"error": str(exc), "applied_count": 0}
            version = contract.version
            # Provenance for the write: the rules landed on a new version of the
            # entity type's resolution contract, which Ontology Studio owns, and
            # the agent's evidence is cited INTO that same target so a reader can
            # ask "what did it read before merging these names".
            locator = {"surface": "vocabulary", "entity_type": entity_type}
            try:
                citations = record_asset_ref_citations(
                    session,
                    raw_asset_refs=source_refs,
                    default_edge_type=_EVIDENCE_EDGE_TYPE,
                    target_kind=AssetKind.ONTOLOGY_WORKSPACE,
                    target_id=workspace.id,
                    target_locator=locator,
                    context=context,
                    tenant_id=tenant_id,
                    user_id=self._user_id,
                    expected_project_id=self._project_id,
                )
            except (UnknownCitationEdgeTypeError, ValueError) as exc:
                session.rollback()
                return {"error": str(exc), "applied_count": 0}
            if not citations:
                # Every ref was a hallucinated or foreign id. The rules are not
                # worth keeping without the evidence that justified them.
                session.rollback()
                return {"error": _UNRESOLVED_EVIDENCE_ERROR, "applied_count": 0}
            actions = record_agent_action(
                session,
                context=context,
                target_kind=AssetKind.ONTOLOGY_WORKSPACE,
                target_id=workspace.id,
                action=self.name(),
                tenant_id=tenant_id,
                user_id=self._user_id,
                target_locator=locator,
                extra={
                    "entity_type_name": entity_type,
                    "contract_version": version,
                    "rules_applied": len(applied),
                },
            )
            records = citations + (1 if actions else 0)
            session.commit()

        return provenance_marker(
            {
                "applied": applied,
                "applied_count": len(applied),
                "contract_version": version,
                "note": (
                    "Rules take effect on the NEXT resolution run: they suppress "
                    "adjudication at blocking time, so they cannot change decisions "
                    "a completed run already made."
                ),
            },
            records=records,
        )


def _ontology_workspace(session: Any, project_id: uuid.UUID) -> OntologyWorkspace | None:
    """The project's Ontology Studio workspace, oldest first.

    Oldest rather than most-recently-touched so repeated rule batches anchor to
    the same asset and the lineage for one entity type stays on one node. The
    branch overlay is ambient, so inside a branch this resolves to the branch's
    working copy when it has one.
    """

    return session.exec(
        select(OntologyWorkspace)
        .where(col(OntologyWorkspace.project_id) == project_id)
        .where(col(OntologyWorkspace.archived_at).is_(None))
        .order_by(col(OntologyWorkspace.created_at))
    ).first()
