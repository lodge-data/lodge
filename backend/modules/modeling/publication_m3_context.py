"""Replay admitted M3 tokenizer traces through the native lossless window contract."""

import math
from copy import deepcopy

from backend.modules.modeling.publication_quality import _json


class _TokenizerTranscript:
    def __init__(self, entries, checkpoint=None):
        if not isinstance(entries, list) or not entries:
            raise ValueError("Complete native tokenizer transcript required")
        self.entries, self.position = entries, 0
        self.checkpoint = checkpoint

    def __call__(self, text, **arguments):
        if self.checkpoint is not None and self.position % 64 == 0:
            self.checkpoint(
                "Replaying complete M3 prompt windows", self.position, len(self.entries)
            )
        if self.position >= len(self.entries):
            raise ValueError("Native tokenizer transcript omitted an intermediate prompt")
        entry = self.entries[self.position]
        self.position += 1
        if (
            entry["text"] != text
            or entry["arguments"] != arguments
            or any(type(value) is not bool for value in entry["arguments"].values())
        ):
            raise ValueError("Native tokenizer text, order or no-truncation arguments changed")
        ids = entry["input_ids"]
        groups = [ids] if isinstance(text, str) else ids
        if (
            not isinstance(groups, list)
            or not groups
            or (not isinstance(text, str) and len(groups) != len(text))
            or any(
                not isinstance(row, list)
                or not row
                or any(type(token) is not int or token < 0 for token in row)
                for row in groups
            )
        ):
            raise ValueError("Native tokenizer capture omits complete integer token IDs")
        return {"input_ids": deepcopy(ids)}


def m3_full_context_evidence(read, descriptor, spec, identity, *, checkpoint=None):
    import hashlib

    from backend.modules.modeling.publication_probe_evidence import _bound_response, _canonical
    from training.m3.datasets.certify_m3_multi_outcome_dataset import MULTI_OUTCOMES
    from training.m3.evaluation.runtime_quality import validate_result
    from training.m3.review.multi_outcome_prompt import (
        DISTILLED_GENERATIVE_PROMPT_CONTRACT,
        DISTILLED_OUTCOME_PREFIX,
    )
    from training.m3.serving.generative_scoring import (
        BROADER_NEITHER,
        BROADER_TO_OUTCOME,
        OUTCOME_SURFACES,
    )
    from training.m3.serving.prompt_preparation import (
        aggregate_window_scores,
        prepare_pair_prompt_groups,
    )

    complete = _json(read, descriptor["input"])
    reference = _json(read, descriptor["reference_tokenization"])
    actual = _json(read, descriptor["runtime_tokenization"])
    metadata = _json(read, descriptor["runtime_metadata"])
    digest = hashlib.sha256(_canonical(complete)).hexdigest()
    if (
        reference.get("schema") != "lodge.model.m3.tokenizer_capture.v1"
        or actual.get("schema") != "lodge.model.m3.window_capture.v1"
        or any(
            capture.get("identity") != identity or capture.get("input_sha256") != digest
            for capture in (reference, actual)
        )
        or metadata.get("model_id") != spec.served_model_id
        or metadata.get("model_meta_sha256") != spec.runtime_identity_sha256
        or metadata.get("render_version") != spec.render_version
        or metadata.get("prompt_contract") != spec.manifest["prompt_contract"]
        or metadata.get("oversize_policy") != "lossless_anchored_windows_v1"
        or metadata.get("max_length") != spec.environment_lock["max_length"]
        or metadata.get("artifact_max_length") != spec.environment_lock["max_length"]
    ):
        raise ValueError("M3 full-context capture belongs to a different input/runtime contract")
    tokenizer = _TokenizerTranscript(reference["calls"], checkpoint)
    generative = metadata["prompt_contract"] == DISTILLED_GENERATIVE_PROMPT_CONTRACT
    continuation = (
        tokenizer(BROADER_NEITHER + DISTILLED_OUTCOME_PREFIX, add_special_tokens=False)["input_ids"]
        if generative
        else []
    )
    budget = metadata["max_length"] - 1 - len(continuation)
    if budget < 1 or metadata.get("max_prompt_length") != budget:
        raise ValueError("M3 native continuation budget changed")
    pairs = []
    for row in complete["rows"]:
        pair = [row["left_text"], row["right_text"]]
        if "identity_evidence" in row:
            pair.append(row["identity_evidence"])
        if any(not isinstance(value, str) or not value for value in pair):
            raise ValueError("M3 full source records and identity evidence are required")
        pairs.append(pair)
    prepared = prepare_pair_prompt_groups(
        pairs, tokenizer=tokenizer, max_length=budget, prompt_contract=metadata["prompt_contract"]
    )
    expected = [
        [{"text": prompt.text, "input_ids": prompt.input_ids} for prompt in group]
        for group in prepared
    ]
    first = [prompt.input_ids for group in prepared for prompt in group]
    second = [ids + continuation for ids in first] if generative else []
    if (
        tokenizer.position != len(tokenizer.entries)
        or actual.get("groups") != expected
        or actual.get("continuation_token_ids") != continuation
        or actual.get("first_pass_input_ids") != first
        or actual.get("second_pass_input_ids") != second
        or not any(len(group) > 1 for group in prepared)
        or any(len(ids) + 1 > metadata["max_length"] for ids in first + second)
    ):
        raise ValueError("M3 native lossless windows or either complete inference pass changed")
    body = _bound_response(read, descriptor, complete, spec, identity, checkpoint)
    scores = actual["window_scores"]
    if len(scores) != len(prepared):
        raise ValueError("M3 window outputs omit an original pair")
    for group, predictions, result in zip(prepared, scores, body["predictions"]):
        if checkpoint:
            checkpoint("Checking complete M3 window outcomes", len(predictions), len(group))
        if len(predictions) != len(group):
            raise ValueError("M3 aggregation omitted a native window")
        for row in predictions:
            validate_result({"outcome": row["predicted_outcome"], "confidence": row["confidence"]})
            distribution = row["outcome_scores"]
            expected = (
                set(BROADER_TO_OUTCOME.values()) | set(OUTCOME_SURFACES)
                if generative
                else set(MULTI_OUTCOMES)
            )
            values = distribution.values()
            if (
                set(distribution) != expected
                or any(
                    type(value) not in (int, float)
                    or not math.isfinite(value)
                    or not 0 <= value <= 1
                    for value in values
                )
                or not math.isclose(sum(values), 1, abs_tol=1e-12)
            ):
                raise ValueError("M3 native window probabilities are incomplete")
            if not math.isclose(
                distribution[row["predicted_outcome"]], max(values), abs_tol=1e-12
            ) or not math.isclose(
                row["confidence"], distribution[row["predicted_outcome"]], abs_tol=1e-12
            ):
                raise ValueError("M3 native window prediction contradicts its complete posterior")
        combined = aggregate_window_scores(predictions)
        if combined["outcome"] != result["outcome"] or not math.isclose(
            combined["confidence"], result["confidence"], rel_tol=1e-12, abs_tol=1e-12
        ):
            raise ValueError(
                "M3 bound provider output differs from complete native window aggregation"
            )
    return {
        "passed": True,
        "oversize_policy": metadata["oversize_policy"],
        "windowed_pairs": sum(len(group) > 1 for group in prepared),
        "windows": len(first),
        "maximum_tokens": metadata["max_length"],
        "input_sha256": digest,
    }
