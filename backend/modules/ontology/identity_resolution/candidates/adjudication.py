"""M3 and LLM adjudication dispatch for resolution candidate pairs."""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import REVIEW_MODE_LLM
from backend.modules.ontology.identity_resolution.candidates.merge_policy import (
    _auto_apply_all_m3_outcomes,
)
from backend.modules.ontology.identity_resolution.candidates.non_discriminative import (
    non_discriminative_entity_ids,
    non_discriminative_min_degree,
)
from backend.modules.ontology.identity_resolution.candidates.pair_review import (
    reviews_every_pair,
)
from backend.modules.ontology.identity_resolution.candidates.probabilistic_fs import (
    BinaryFSConfig,
    run_binary_fs_pair_scores,
)
from backend.modules.ontology.identity_resolution.candidates.property_conflicts import (
    property_comparison_values,
)
from backend.modules.ontology.identity_resolution.candidates.reranker_rendering import (
    _entity_snapshot,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_HUMAN_REVIEW,
    RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    RESOLUTION_ENGINE_LLM_JUDGE,
    RESOLUTION_ENGINE_PROBABILISTIC_FS,
    PairResolutionResult,
)
from backend.modules.ontology.identity_resolution.contract_policy_columns import (
    without_delegations,
)
from backend.modules.ontology.identity_resolution.decisions.stale_fs_rejections import (
    restamp_or_release_stale_fs_rejections,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    INSUFFICIENT_CONTEXT,
    SAME_ENTITY,
    SPECIALIZATION_OUTCOMES,
    PairResolution,
)
from backend.modules.ontology.identity_resolution.runs.progress import ResolutionRunProgress
from backend.modules.ontology.identity_resolution.types import AdjudicatorFailedError

if TYPE_CHECKING:
    from backend.models.knowledge.identity_resolution import EntityResolutionContract
    from backend.modules.ontology.identity_resolution.durable_checkpoints import (
        ResolutionCheckpointStore,
    )

logger = logging.getLogger(__name__)

# Settings read only after M3 answers (thresholds, the policy choosing them, the
# FS pre-stage that picks which pairs reach M3, labels). They decide what a
# verdict does, not what it is, so they stay out of the scorer's identity.
_POST_SCORING_METADATA_KEYS = frozenset(
    {
        "binary_fs_scorer",
        "binary_fs_scorer_revision",
        "learned_scorer_auto_merge_min_confidence",
        "learned_scorer_cannot_link_min_confidence",
        "learned_scorer_display_name",
        "learned_scorer_threshold_policy",
        "shadowed_declared_composite_keys",
        "shadowed_declared_identifier_roles",
    }
)
_POST_SCORING_SERVED_KEYS = frozenset({"outcome_auto_thresholds"})


def scorer_identity(
    contract: Any, *, served_metadata: dict[str, Any], configured_model: bool
) -> str:
    """What makes M3 return what it returns, and nothing else.

    Stored verdicts (``pair_verdicts``) and scored-pair checkpoints are keyed by
    it, so it must change whenever the model's answer could: the served
    metadata (model, checkpoint, render version, prompt contract) and, for a
    governed deployment, every contract setting not known to be applied after
    scoring. Unknown settings stay in, so a new one invalidates rather than
    reuses. The receipts say who authorized the model, not which model scores,
    so re-signing them on a policy-identical save changes nothing here.
    """

    served = {
        key: value for key, value in served_metadata.items() if key not in _POST_SCORING_SERVED_KEYS
    }
    if not configured_model:
        return json.dumps(served, sort_keys=True, separators=(",", ":"))
    pin = {
        key: value
        for key, value in without_delegations(contract.metadata_json).items()
        if key not in _POST_SCORING_METADATA_KEYS
    }
    return json.dumps(
        {"served_metadata": served, "governed_pin": pin}, sort_keys=True, separators=(",", ":")
    )


_DECISIVE_OUTCOMES = frozenset({SAME_ENTITY, DISTINCT}) | SPECIALIZATION_OUTCOMES
_MODEL_THRESHOLD_POLICY = "model"
_CONTRACT_THRESHOLD_POLICY = "contract"


@dataclass(frozen=True)
class AdjudicationDependencies:
    """Runtime scorer functions injected by the public candidates facade."""

    learned_scorer_remote_url: Callable[[], str | None]
    learned_scorer_model_path: Callable[[Any], str | None]
    learned_scorer_render_version: Callable[[Any], int]
    validate_remote_scorer_contract: Callable[[str, Any], dict[str, Any]]
    remote_scorer_outcome_thresholds: Callable[[str], dict[str, float] | None]
    run_learned_pair_scores: Callable[..., PairResolutionResult | None]
    run_llm_judge_pair_scores: Callable[..., PairResolutionResult | None]


def _withhold_non_discriminative(
    session: Session,
    *,
    contract: EntityResolutionContract,
    escalate: set[str],
) -> set[str]:
    """Escalation keys whose endpoints are non-discriminative names.

    Returns the keys to withhold, empty when the filter is disabled or nothing
    qualifies. Degree is computed once per dispatch rather than per pair.
    """

    min_degree = non_discriminative_min_degree(contract)
    if min_degree <= 0:
        return set()
    # A contract without a project has no corpus to measure degree against, so
    # there is nothing to withhold -- not a bypass, an empty question.
    if contract.project_id is None:
        return set()
    hub_ids = non_discriminative_entity_ids(
        session,
        project_id=contract.project_id,
        tenant_id=contract.tenant_id,
        entity_type_name=contract.entity_type_name,
        min_degree=min_degree,
    )
    if not hub_ids:
        return set()
    withheld: set[str] = set()
    for key in escalate:
        left, _, right = key.partition(":")
        try:
            endpoints = (uuid.UUID(left), uuid.UUID(right))
        except ValueError:
            continue
        if endpoints[0] in hub_ids or endpoints[1] in hub_ids:
            withheld.add(key)
    return withheld


def _remote_scorer(
    session: Session,
    *,
    contract: EntityResolutionContract,
    dependencies: AdjudicationDependencies,
) -> tuple[str | None, bool]:
    """The M3 endpoint this contract scores with, and whether it is a configured model."""

    from backend.modules.ontology.identity_resolution.scoring_models import (
        resolution_scorer_url,
    )

    assert contract.project_id is not None
    try:
        remote_scorer_url = resolution_scorer_url(
            session,
            project_id=contract.project_id,
            metadata=contract.metadata_json or {},
        )
    except ValueError as exc:
        raise AdjudicatorFailedError(str(exc)) from exc
    configured_model = (contract.metadata_json or {}).get(
        "resolution_scoring_method"
    ) == "configured_model"
    if configured_model and not remote_scorer_url:
        raise AdjudicatorFailedError("The configured Model Workspace deployment is unavailable")
    remote_scorer_url = remote_scorer_url or dependencies.learned_scorer_remote_url()
    if dependencies.learned_scorer_model_path(contract) and not remote_scorer_url:
        raise AdjudicatorFailedError(
            "Entity resolution contract pins an M3 model but the worker has no learned scorer "
            "endpoint; refusing to fall back to the LLM judge"
        )
    return remote_scorer_url, configured_model


def _route_undecided_to_review(
    outcomes: dict[str, PairResolution],
    backends: dict[str, str],
    undecided_keys: set[str],
    *,
    backend: str,
    reason: str,
) -> tuple[dict[str, PairResolution], dict[str, str], None]:
    """Give every undecided pair to a person.

    ``insufficient_context`` is the outcome classification always routes to
    review: never an auto-merge and never a cannot-link. The pair is reported
    under the backend that decided to ask a human: the review-every-pair route,
    or ``human_review`` when no adjudicator exists.
    """

    for key in undecided_keys:
        outcomes[key] = PairResolution(INSUFFICIENT_CONTEXT, 0.0, reason)
        backends[key] = backend
    if undecided_keys:
        logger.info(
            "routed %d pair(s) to human review via %s",
            len(undecided_keys),
            backend,
        )
    return outcomes, backends, None


def adjudicate_pairs(
    session: Session,
    *,
    contract: EntityResolutionContract,
    entities: list[Any],
    scoreable_keys: set[str],
    dependencies: AdjudicationDependencies,
    progress: ResolutionRunProgress | None = None,
    checkpoint_store: ResolutionCheckpointStore | None = None,
) -> tuple[dict[str, PairResolution], dict[str, str], str | None]:
    """Adjudicate pairs with M3 first, the LLM judge second, and people last.

    Never refuses for lack of a model: pairs no adjudicator could decide are
    routed to human review under the ``human_review`` backend.
    """

    required_model = (contract.metadata_json or {}).get("llm_judge_model")
    if required_model is not None and (
        not isinstance(required_model, str) or not required_model.strip()
    ):
        raise AdjudicatorFailedError("llm_judge_model must name a model")
    judge_kwargs: dict[str, Any] = {"tenant_id": contract.tenant_id}
    if required_model:
        judge_kwargs["required_model"] = required_model

    scored_kwargs: dict[str, Any] = (
        {"on_scored": progress.scoring_scored_add} if progress is not None else {}
    )
    checkpoint_kwargs: dict[str, Any] = (
        {"checkpoint_store": checkpoint_store} if checkpoint_store is not None else {}
    )
    if contract.project_id is None:
        raise AdjudicatorFailedError("Entity resolution contract has no project scope")
    try:
        review_every_pair = reviews_every_pair(contract.metadata_json)
    except ValueError as exc:
        raise AdjudicatorFailedError(str(exc)) from exc
    if review_every_pair:
        # Before the FS lane, which could otherwise merge its confident tail
        # on a contract that asked for every pair to be reviewed.
        return _route_undecided_to_review(
            {},
            {},
            set(scoreable_keys),
            backend=RESOLUTION_ENGINE_HUMAN_REVIEW,
            reason="the contract sends every candidate pair to human review",
        )
    fs_config = BinaryFSConfig.from_contract_metadata(contract.metadata_json)
    remote_scorer_url, configured_model = _remote_scorer(
        session, contract=contract, dependencies=dependencies
    )

    # Opt-in binary pre-stage. Off unless this contract enabled it, and even
    # then it only reports the confident tails: everything it defers -- which is
    # every pair that could be a specialization, since those are similar but not
    # near-identical -- flows on to M3 below exactly as if this had not run.
    outcomes: dict[str, PairResolution] = {}
    backends: dict[str, str] = {}
    if fs_config.enabled:

        def comparison_snapshot(entity: Any) -> dict[str, Any]:
            snapshot = _entity_snapshot(entity)
            properties = dict(snapshot.get("properties") or {})
            snapshot["properties"] = {
                **properties,
                **property_comparison_values(properties, rules=contract.cannot_link_rules or []),
            }
            return snapshot

        fs_result = run_binary_fs_pair_scores(
            entities=entities,
            pair_keys=scoreable_keys,
            config=fs_config,
            entity_snapshot=comparison_snapshot,
        )
        fs_outcomes = restamp_or_release_stale_fs_rejections(
            session, contract=contract, outcomes=fs_result.outcomes, pair_keys=scoreable_keys
        )
        for key, resolution in fs_outcomes.items():
            if fs_config.proposes_only:
                # A proposal, not a decision: the pair goes to review carrying
                # the lane's lean, so a reviewer sees likely matches first and
                # nothing FS says becomes a merge or a cannot-link.
                resolution = PairResolution(
                    INSUFFICIENT_CONTEXT,
                    resolution.confidence,
                    f"binary FS proposes {resolution.outcome}: {resolution.rationale}".strip(),
                )
            outcomes[key] = resolution
            backends[key] = RESOLUTION_ENGINE_PROBABILISTIC_FS
        scoreable_keys = scoreable_keys - set(outcomes)
        # Count FS verdicts as scored. The workload total was sized from the full
        # scoreable set, so without this the bar stalls short of its total by
        # exactly the number of pairs this lane spared M3 -- a progress display
        # that never completes on a run that finished fine.
        if progress is not None:
            progress.scoring_scored_add(len(outcomes))
        logger.info(
            "binary FS pre-stage decided %d pair(s); %d remain for the categorical adjudicators",
            len(outcomes),
            len(scoreable_keys),
        )
    m3_result: PairResolutionResult | None = None
    if remote_scorer_url and scoreable_keys:
        if configured_model:
            from backend.modules.ontology.identity_resolution.candidates.governed_scoring import (
                configured_model_scoring_metadata,
            )

            served_metadata = configured_model_scoring_metadata(session, contract=contract)
        else:
            served_metadata = dependencies.validate_remote_scorer_contract(
                remote_scorer_url, contract
            )
        model_identity = scorer_identity(
            contract, served_metadata=served_metadata, configured_model=bool(configured_model)
        )
        governed_kwargs: dict[str, Any] = {}
        if configured_model:
            from backend.modules.ontology.identity_resolution.candidates.governed_scoring import (
                configured_model_batch_scorer,
            )

            governed_scorer = configured_model_batch_scorer(
                session,
                contract=contract,
                model_identity=model_identity,
                on_wait=progress.checkpoint if progress is not None else None,
                progress=progress,
            )
            governed_kwargs["score_batch"] = governed_scorer
            governed_kwargs["max_in_flight"] = governed_scorer.max_in_flight
            governed_kwargs["batch_bytes"] = governed_scorer.batch_bytes
        m3_result = dependencies.run_learned_pair_scores(
            model_path=dependencies.learned_scorer_model_path(contract) or "",
            entities=entities,
            pair_keys=scoreable_keys,
            remote_url=remote_scorer_url,
            render_version=dependencies.learned_scorer_render_version(contract),
            model_identity=model_identity,
            **governed_kwargs,
            **checkpoint_kwargs,
            **scored_kwargs,
        )

    error: str | None = None
    escalate: set[str] = set()
    if m3_result is not None:
        assert remote_scorer_url is not None
        error = m3_result.error
        if _auto_apply_all_m3_outcomes(contract):
            fallback_threshold = 0.0
            per_outcome: dict[str, float] = {}
        else:
            fallback_threshold = contract.auto_apply_confidence
            threshold_policy = str(
                (contract.metadata_json or {}).get(
                    "learned_scorer_threshold_policy", _MODEL_THRESHOLD_POLICY
                )
            ).strip()
            if threshold_policy == _MODEL_THRESHOLD_POLICY:
                per_outcome = (
                    {
                        key: float(value)
                        for key, value in served_metadata["outcome_auto_thresholds"].items()
                    }
                    if configured_model
                    else dependencies.remote_scorer_outcome_thresholds(remote_scorer_url) or {}
                )
            elif threshold_policy == _CONTRACT_THRESHOLD_POLICY:
                per_outcome = {}
            else:
                raise AdjudicatorFailedError(
                    "learned_scorer_threshold_policy must be 'model' or 'contract'"
                )
        for key in scoreable_keys:
            resolution = m3_result.outcomes.get(key) or PairResolution(INSUFFICIENT_CONTEXT, 0.0)
            threshold = per_outcome.get(resolution.outcome, fallback_threshold)
            if resolution.outcome in _DECISIVE_OUTCOMES and resolution.confidence >= threshold:
                outcomes[key] = resolution
                backends[key] = RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER
            else:
                escalate.add(key)
    else:
        escalate = set(scoreable_keys)

    logger.info(
        "resolution adjudication dispatch: scoreable=%d m3_outcomes=%d escalations=%d "
        "review_mode=%s",
        len(scoreable_keys),
        len(m3_result.outcomes) if m3_result is not None else 0,
        len(escalate),
        contract.review_mode,
    )

    if escalate:
        # A pair is only worth an LLM if the question is answerable. When an
        # endpoint is already uncertain against dozens of other entities, its
        # name carries no identifying information, and the judge can only
        # repeat "insufficient context" at a much higher price or invent a
        # confident answer. Those pairs stay in review, where a human can see
        # the pattern rather than a per-pair verdict.
        withheld = _withhold_non_discriminative(
            session,
            contract=contract,
            escalate=escalate,
        )
        if withheld:
            escalate = escalate - withheld
            logger.info(
                "withheld %d escalation(s) touching non-discriminative entities; "
                "%d remain for the judge",
                len(withheld),
                len(escalate),
            )

    if escalate:
        escalate_to_judge = m3_result is None or contract.review_mode == REVIEW_MODE_LLM
        if progress is not None and m3_result is not None and escalate_to_judge:
            progress.scoring_total_add(len(escalate))
        judge_result = (
            dependencies.run_llm_judge_pair_scores(
                session,
                entities=entities,
                pair_keys=escalate,
                **judge_kwargs,
                **checkpoint_kwargs,
                **scored_kwargs,
            )
            if escalate_to_judge
            else None
        )
        if judge_result is not None:
            error = error or judge_result.error
            for key in escalate:
                outcomes[key] = judge_result.outcomes.get(key) or PairResolution(
                    INSUFFICIENT_CONTEXT, 0.0
                )
                backends[key] = RESOLUTION_ENGINE_LLM_JUDGE
        elif m3_result is None:
            # No M3 and no judge. Refusing made a contract unrunnable the moment
            # a model went away, so the declared fallback is people: every pair
            # nobody could adjudicate goes to review, and any verdicts the binary
            # FS lane already reached stand. The run reports the human_review
            # backend, so the degradation is visible rather than silent.
            logger.warning(
                "no adjudicator for %d pair(s); sending them to human review and keeping "
                "the %d verdict(s) already decided",
                len(escalate),
                len(outcomes),
            )
            return _route_undecided_to_review(
                outcomes,
                backends,
                escalate,
                backend=RESOLUTION_ENGINE_HUMAN_REVIEW,
                reason="no adjudicator is available (M3 is not served and no LLM judge is "
                "configured); sent to human review",
            )
        else:
            # Escalation asks for a second opinion. When there is no judge to
            # give one, the answer is not to hand every pair to a human: that
            # made auto_merge and cannot_link both zero on world_object, so the
            # frontier never shrank and the fixpoint could not converge -- 25k
            # distinct verdicts sat in review, 14k of them above the contract's
            # own auto-accept threshold.
            #
            # So M3's tentative verdict stands and the contract's thresholds
            # decide it, exactly as they do for an unescalated pair. Anything
            # short of those thresholds still lands in review on its own merits.
            # Warned unconditionally: this silently degraded before because the
            # only warning was gated on review_mode.
            logger.warning(
                "M3 escalated %d uncertain pairs but no LLM judge is configured; "
                "falling back to M3's verdict under the contract thresholds. "
                "Configure a judge to adjudicate these directly.",
                len(escalate),
            )
            for key in escalate:
                tentative = m3_result.outcomes.get(key) or PairResolution(INSUFFICIENT_CONTEXT, 0.0)
                if tentative.outcome == SAME_ENTITY:
                    # A merge is the only irreversible outcome, and this pair is
                    # here precisely because it failed its calibrated threshold.
                    # Letting the verdict stand would merge on the model's own
                    # doubt: "C/FE" against its China branch scored 0.335, and
                    # merges like it bridged clusters into a 13,171-member
                    # component. Hold it, preserving the tentative outcome in the
                    # rationale so a reviewer sees what the model leaned toward.
                    tentative = PairResolution(
                        INSUFFICIENT_CONTEXT,
                        tentative.confidence,
                        f"unjudged below-threshold same_entity: {tentative.rationale}".strip(),
                    )
                outcomes[key] = tentative
                backends[key] = RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER
    return outcomes, backends, error
