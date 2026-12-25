import { useOperationConnectionRepair } from "./useOperationConnectionRepair";
import { OperationConnectionSummary } from "./OperationConnectionSummary";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { ApiRequestError } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  fetchEmailSendPreview,
  fetchOperationProvenance,
  isAgentOutputReview,
  type EmailSendPreview,
  type OperationProvenance,
  type OperationRunSummary,
} from "@/modules/approvals/api";
import {
  operationLabel,
  targetLabel,
  confirmCopy,
  DECISION_IS_PRIMARY,
  DECISION_LABELS,
  computeEdits,
  isRecipientsField,
  reviewDecisionsFor,
  reviewFields,
  submitReviewDecision,
  type ReviewDecision,
} from "@/modules/approvals/operationReview";
import { REVIEW_API } from "@/modules/approvals/reviewApi";
import { RecipientsEditor } from "@/modules/approvals/RecipientsEditor";
import { ReviewEvidenceNotes } from "@/modules/approvals/ReviewEvidenceNotes";
import { ReviewFieldEditor } from "@/modules/approvals/ReviewFieldEditor";
import { ArtifactPreviewCard } from "@/modules/research-agent/preview/ArtifactPreviewCard";
import { effectSummary } from "@/modules/admin/entityTypes/actionSummaries";
import type { OperationTypeSummary } from "@/modules/admin/entityTypes/types";
import { operationFormFromSummary } from "@/modules/admin/entityTypes/operationFormUtils";
import { useConfirm } from "@/providers/ConfirmProvider";
import { useI18n, defineSourceText } from "@/lib/i18n";

function errMessage(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) return error.message || fallback;
  if (error instanceof Error) return error.message || fallback;
  return fallback;
}

/** Shared review UI for one pending governed operation, used by both the
 * automation run panel and the Approvals page. Renders the operation's
 * editable fields (parameters + the target properties its effects read,
 * prefilled; readonly ones disabled) and the decision buttons the operation
 * declares. Approve persists edits then runs; Request revision transitions the
 * target; Reject cancels. Everything is derived from the operation's own
 * declarations - no per-operation code, no hardcoded fields. */
export function OperationReviewCard({
  run,
  onDone,
  disabled = false,
}: {
  run: OperationRunSummary;
  /** Refetch after a decision resolves. */
  onDone: () => void | Promise<void>;
  disabled?: boolean;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const connection = useOperationConnectionRepair(run);
  const [acting, setActing] = useState<ReviewDecision | null>(null);
  const [dismissed, setDismissed] = useState(false);
  // Pre-send preview for email operations (From/To/Subject resolved without
  // sending). Skip the request entirely for adapters known not to send email.
  const maybeEmail =
    run.execution_adapter == null || run.execution_adapter === "email";
  const [emailPreview, setEmailPreview] = useState<EmailSendPreview | null>(
    null,
  );
  useEffect(() => {
    if (!maybeEmail) {
      setEmailPreview(null);
      return;
    }
    let live = true;
    fetchEmailSendPreview(run.id)
      .then((preview) => {
        if (live) setEmailPreview(preview);
      })
      .catch(() => {
        if (live) setEmailPreview(null);
      });
    return () => {
      live = false;
    };
  }, [run.id, maybeEmail]);

  // Decision-provenance chain: fetched lazily on expand for pipeline/agent runs
  // so opening a large approvals queue does not trigger an N+1 request storm.
  const hasProvenance =
    Boolean(run.managed_pipeline_run_id) || run.proposed_by_kind === "agent";
  const [provenance, setProvenance] = useState<OperationProvenance | null>(
    null,
  );
  const [provenanceOpen, setProvenanceOpen] = useState(false);
  useEffect(() => {
    setProvenance(null);
    setProvenanceOpen(false);
  }, [run.id]);
  useEffect(() => {
    if (!hasProvenance || !provenanceOpen || provenance !== null) return;
    let live = true;
    fetchOperationProvenance(run.id)
      .then((chain) => {
        if (live) setProvenance(chain);
      })
      .catch(() => {
        if (live) setProvenance(null);
      });
    return () => {
      live = false;
    };
  }, [hasProvenance, provenance, provenanceOpen, run.id]);

  const fields = useMemo(() => reviewFields(run), [run]);
  const agentOutput = isAgentOutputReview(run);
  const decisions = useMemo(() => reviewDecisionsFor(run), [run]);
  const effectSentences = useMemo(() => {
    if (!run.effect_schema?.effects?.length) return [];
    const form = operationFormFromSummary({
      id: run.operation_type_id,
      name: run.operation_name ?? "",
      display_name: operationLabel(run),
      parameter_schema: run.parameter_schema,
      effect_schema: run.effect_schema,
      allowed_source_states: [],
      resulting_state: null,
      execution_adapter: "",
      status: "active",
    } as OperationTypeSummary);
    return form.effects.map((effect) => effectSummary(effect, form.inputs));
  }, [run]);

  const signature = useMemo(
    () => fields.map((field) => `${field.key}=${field.text}`).join("|"),
    [fields],
  );
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(fields.map((field) => [field.key, field.text])),
  );
  useEffect(() => {
    const timer = window.setTimeout(
      () =>
        setValues(
          Object.fromEntries(fields.map((field) => [field.key, field.text])),
        ),
      0,
    );
    return () => window.clearTimeout(timer);
  }, [signature]); // eslint-disable-line react-hooks/exhaustive-deps

  const busy = disabled || acting !== null;

  const decide = async (decision: ReviewDecision) => {
    const copy = confirmCopy(decision, run);
    const ok = await confirm({
      title: i18nT(copy.title),
      description: i18nT(copy.description),
      confirmLabel: i18nT(copy.confirmLabel),
      ...(copy.destructive ? { variant: "destructive" as const } : {}),
    });
    if (!ok) return;
    setActing(decision);
    try {
      const edits = decision === "approve" ? computeEdits(fields, values) : {};
      await submitReviewDecision({
        run,
        decision,
        edits,
        api: REVIEW_API,
        onApproved:
          decision === "approve"
            ? async () => {
                setDismissed(true);
                await onDone();
              }
            : undefined,
      });
      toast.success(
        i18nT('{value0}: "{value1}"', {
          value0: i18nT(DECISION_LABELS[decision]),
          value1: operationLabel(run),
        }),
      );
      if (decision !== "approve") await onDone();
    } catch (error) {
      try {
        if (await connection.repair(error)) {
          toast.info(
            defineSourceText(
              "Connection ready. Review and approve the action again.",
            ),
          );
          await onDone();
          return;
        }
      } catch (repairError) {
        toast.error(
          errMessage(
            repairError,
            defineSourceText("Could not reconnect this action."),
          ),
        );
        return;
      }
      toast.error(
        errMessage(
          error,
          i18nT("Failed to {value0}", {
            value0: i18nT(DECISION_LABELS[decision]).toLowerCase(),
          }),
        ),
      );
      // The run may have failed or been decided elsewhere, so a card left as it
      // was would offer an approval the server can only refuse.
      await onDone();
    } finally {
      setActing(null);
    }
  };

  if (dismissed) return connection.dialog;

  return (
    <>
      {connection.dialog}
      <div className="space-y-3 rounded-md border border-border bg-card p-3">
        <div className="flex min-w-0 items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="truncate text-sm font-medium text-foreground">
              {operationLabel(run)}
            </div>
            <div className="truncate text-xs text-muted-foreground">
              {targetLabel(run)}
            </div>
          </div>
          {agentOutput ? (
            <span className="shrink-0 rounded border selection-glass px-1.5 py-0.5 text-caption font-medium text-foreground">
              {i18nT("Agent result")}
            </span>
          ) : run.project_branch_id ? (
            <span className="shrink-0 rounded border border-amber-400/50 bg-amber-400/10 px-1.5 py-0.5 text-caption font-medium text-amber-200">
              {i18nT("Approval required")}
            </span>
          ) : null}
        </div>
        <ReviewEvidenceNotes run={run} fields={fields} />

        <OperationConnectionSummary result={run.result} />
        {hasProvenance &&
        (provenance === null ||
          provenance.steps.length > 0 ||
          provenance.origin !== "manual") ? (
          <div className="rounded-md border border-border/60 bg-muted/20">
            <button
              type="button"
              onClick={() => setProvenanceOpen((open) => !open)}
              className="flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-caption font-medium text-foreground"
            >
              <span className="flex items-center gap-1.5">
                {i18nRich("<tag0> {value0} </tag0> Why this action", {
                  value0: provenanceOpen ? "▾" : "▸",
                  tag0: (chunks) => (
                    <span className="text-muted-foreground">{chunks}</span>
                  ),
                })}
              </span>
              {provenance && provenance.steps.length > 0 ? (
                <span className="rounded border selection-tint px-1.5 py-0.5 text-caption font-medium text-foreground">
                  {provenance.depth > 0
                    ? i18nT("traced {value0} steps", {
                        value0: provenance.steps.length,
                      })
                    : i18nT("1 step")}
                </span>
              ) : null}
            </button>
            {provenanceOpen ? (
              <div className="space-y-1.5 border-t border-border/50 px-2.5 py-2">
                {provenance === null ? (
                  <div className="text-caption text-muted-foreground">
                    {i18nT("Loading…")}
                  </div>
                ) : provenance.steps.length > 0 ? (
                  <ol className="space-y-1.5">
                    {provenance.steps.map((step, index) => (
                      <li
                        key={step.node_key}
                        className="flex gap-2 text-caption leading-snug"
                      >
                        <span className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-surface-active text-[9px] font-semibold text-foreground">
                          {index + 1}
                        </span>
                        <span className="min-w-0">
                          <span className="font-medium text-foreground">
                            {step.label}
                          </span>
                          {step.decision ? (
                            <span className="text-muted-foreground">
                              {" — "}
                              {step.decision}
                            </span>
                          ) : null}
                          {step.evidence_count > 0 ? (
                            <span className="text-muted-foreground/70">
                              {i18nRich("( {value0} evidence)", {
                                value0: step.evidence_count,
                              })}
                            </span>
                          ) : null}
                        </span>
                      </li>
                    ))}
                  </ol>
                ) : (
                  <div className="text-caption text-muted-foreground">
                    {provenance.summary}
                  </div>
                )}
              </div>
            ) : null}
          </div>
        ) : null}

        {emailPreview ? (
          <div className="space-y-1 rounded-md border selection-tint p-2.5 text-caption leading-snug">
            <div className="text-caption font-semibold text-primary">
              {i18nT("On approve, this email sends")}
            </div>
            <div>
              <span className="text-muted-foreground">{i18nT("From:")}</span>
              <span className="font-medium text-foreground">
                {emailPreview.from_address ?? i18nT("(sender not configured)")}
              </span>
            </div>
            <div className="flex gap-1">
              <span className="shrink-0 text-muted-foreground">
                {i18nT("To:")}
              </span>
              <span className="break-all font-medium text-foreground">
                {emailPreview.to.length > 0
                  ? emailPreview.to.join(", ")
                  : (emailPreview.recipient_error ?? i18nT("(no recipients)"))}
              </span>
            </div>
            {emailPreview.subject ? (
              <div>
                <span className="text-muted-foreground">
                  {i18nT("Subject:")}
                </span>
                <span className="text-foreground">{emailPreview.subject}</span>
              </div>
            ) : null}
          </div>
        ) : null}

        {effectSentences.length > 0 ? (
          <ul className="space-y-0.5">
            {effectSentences.map((sentence, index) => (
              <li
                key={index}
                className="flex gap-1.5 text-caption leading-snug text-muted-foreground"
              >
                <span className="text-muted-foreground/60">•</span>
                <span>{sentence}</span>
              </li>
            ))}
          </ul>
        ) : null}

        {run.run_deliverables?.length ? (
          <div className="space-y-1.5">
            <div className="text-caption font-medium text-foreground">
              {i18nT(
                "{count, plural, one {Review the deliverable} other {Review the deliverables}}",
                { count: run.run_deliverables.length },
              )}
            </div>
            {run.run_deliverables.map((deliverable) => (
              <ArtifactPreviewCard
                key={deliverable.file_id}
                projectId={run.project_id}
                artifact={{
                  assetKind: "file",
                  assetId: deliverable.file_id,
                  displayName: deliverable.filename,
                  filename: deliverable.filename,
                  sizeBytes: deliverable.size_bytes || null,
                  version: null,
                  renderedPages: null,
                }}
              />
            ))}
          </div>
        ) : null}

        {fields.length > 0 ? (
          <div className="space-y-2">
            {fields.map((field) => {
              const value = values[field.key] ?? field.text;
              const onChange = (text: string) =>
                setValues((prev) => ({ ...prev, [field.key]: text }));
              if (isRecipientsField(field)) {
                return (
                  <div key={field.key} className="space-y-1">
                    <label
                      className="text-caption font-medium text-foreground"
                      htmlFor={field.key}
                    >
                      {field.label}
                    </label>
                    <RecipientsEditor
                      id={field.key}
                      value={value}
                      disabled={busy || field.readonly}
                      onChange={onChange}
                    />
                  </div>
                );
              }
              if (field.resolvedEntityName) {
                return (
                  <div key={field.key} className="space-y-1">
                    <div className="text-caption font-medium text-foreground">
                      {field.label}
                    </div>
                    <div className="border border-input bg-muted/20 px-3 py-2">
                      <div className="text-sm text-foreground">
                        {field.resolvedEntityName}
                      </div>
                      <div className="text-caption text-muted-foreground">
                        {i18nT("Selected object")}
                      </div>
                    </div>
                  </div>
                );
              }
              return (
                <ReviewFieldEditor
                  key={field.key}
                  field={field}
                  value={value}
                  disabled={busy || field.readonly}
                  onChange={onChange}
                />
              );
            })}
          </div>
        ) : (
          <p className="text-xs text-muted-foreground">
            {i18nT(
              "This operation derives its values from the target object - nothing to edit before deciding.",
            )}
          </p>
        )}

        {run.can_approve === false ? (
          <p className="text-right text-xs text-muted-foreground">
            {i18nT("Waiting for an approver")}
          </p>
        ) : (
          <div className="flex flex-wrap justify-end gap-2">
            {decisions.map((decision) => (
              <Button
                key={decision}
                size="sm"
                variant={DECISION_IS_PRIMARY[decision] ? "default" : "outline"}
                disabled={busy}
                onClick={() => void decide(decision)}
              >
                {decision === "approve"
                  ? agentOutput
                    ? i18nT("Approve & apply")
                    : i18nT("Approve & run")
                  : i18nT(DECISION_LABELS[decision])}
              </Button>
            ))}
          </div>
        )}
      </div>
    </>
  );
}
