import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { IconArrowLeft, IconLoader2 } from "@tabler/icons-react";

import { extractErrorMessage } from "@/api/response";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { IconAction } from "@/components/ui/icon-action";
import { ErrorNote } from "@/components/ui/section";
import { SkeletonRows } from "@/components/ui/skeleton-patterns";
import { usePolledFetch } from "@/hooks/usePolledFetch";
import { useI18n } from "@/lib/i18n";
import { openWorkspaceInNewChat } from "@/modules/publishing/conversationOpenApi";

import {
  applyAppTemplateUpdate,
  previewAppTemplateUpdate,
  type AppTemplateInstallSummary,
  type AppTemplateUpdatePreview,
  type AppTemplateUpdateRequest,
  type AppTemplateUpdateResult,
} from "./api";
import { unansweredSockets, type BindingChoices } from "./bindingForm";
import { fitConversationPath } from "./installReport";
import { LoadFailure } from "./LoadFailure";
import { SocketBindingForm } from "./SocketBindingForm";
import { loadTargetOntology } from "./targetOntology";
import { UpdateChanges } from "./UpdateChanges";
import { UpdateConflicts } from "./UpdateConflicts";
import { UpdateReportView } from "./UpdateReportView";
import {
  buildApply,
  establishedEndTitles,
  hasNewSockets,
  initialUpdateChoices,
  NO_ANSWERS,
  openConflicts,
  updateRequest,
  type ConflictAnswers,
} from "./updateForm";
import { withReadableError } from "./useAppTemplateCatalog";
import { handedPrompt } from "@/modules/research-agent/handedPrompt";

type Step =
  /** ``request`` is ``null`` for the first preview, before any answers. */
  | {
      kind: "loading";
      request: AppTemplateUpdateRequest | null;
      choices: BindingChoices | null;
    }
  /** The version adds record or link types; ``choices`` is ``null`` until
   *  the installer changes an answer, so the suggestions show. */
  | {
      kind: "sockets";
      preview: AppTemplateUpdatePreview;
      choices: BindingChoices | null;
    }
  | {
      kind: "review";
      preview: AppTemplateUpdatePreview;
      request: AppTemplateUpdateRequest;
      choices: BindingChoices | null;
      answers: ConflictAnswers;
    }
  | { kind: "report"; result: AppTemplateUpdateResult };

/**
 * Updates an app installed from a template to the latest version: answer
 * the record and link types new in it, review every change, resolve every
 * conflict, then apply. Nothing is written before Update, and the update is
 * refused when anything changed after the review.
 */
export function UpdateAppTemplateDialog({
  projectId,
  install,
  onClose,
  onUpdated,
}: {
  projectId: string;
  install: AppTemplateInstallSummary;
  onClose: () => void;
  /** Runs once the update has committed. */
  onUpdated?: () => void;
}) {
  const { t: i18nT } = useI18n();
  const navigate = useNavigate();
  const [step, setStep] = useState<Step>({
    kind: "loading",
    request: null,
    choices: null,
  });
  const [busy, setBusy] = useState<"updating" | "opening" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [ontologyAttempt, setOntologyAttempt] = useState(0);
  const ontology = usePolledFetch(
    step.kind === "sockets" ? `${projectId}:${ontologyAttempt}` : null,
    (signal) => loadTargetOntology(projectId, signal),
    null,
  );

  const loadingRequest = step.kind === "loading" ? step.request : undefined;
  const loadingChoices = step.kind === "loading" ? step.choices : null;
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (loadingRequest === undefined) return;
    const controller = new AbortController();
    setLoadError(null);
    withReadableError(
      previewAppTemplateUpdate(
        projectId,
        install.id,
        loadingRequest ?? {
          to_version: install.latest_version ?? undefined,
          entity_types: {},
          relationship_types: {},
        },
        controller.signal,
      ),
    ).then(
      (preview) => {
        if (controller.signal.aborted) return;
        setStep(
          loadingRequest === null && hasNewSockets(preview)
            ? { kind: "sockets", preview, choices: null }
            : {
                kind: "review",
                preview,
                request: loadingRequest ?? updateRequest(preview, null),
                choices: loadingChoices,
                answers: NO_ANSWERS,
              },
        );
      },
      (failure: Error) => {
        if (!controller.signal.aborted) setLoadError(failure.message);
      },
    );
    return () => controller.abort();
    // ``loadingChoices`` travels with ``loadingRequest``; the request decides.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, install.id, install.latest_version, loadingRequest, attempt]);

  const target = ontology.data;
  const choices = useMemo(
    () =>
      step.kind === "sockets" && target
        ? (step.choices ?? initialUpdateChoices(step.preview, target))
        : null,
    [step, target],
  );
  const socketsLeft =
    step.kind === "sockets" && choices && target
      ? unansweredSockets(step.preview.new_sockets, choices, target).length
      : null;
  const conflictsLeft =
    step.kind === "review"
      ? openConflicts(step.preview, step.answers).length
      : null;

  const reviewAgain = useCallback(() => {
    setError(null);
    setStep((current) =>
      current.kind === "review" || current.kind === "loading"
        ? {
            kind: "loading",
            request: current.request,
            choices: current.choices,
          }
        : { kind: "loading", request: null, choices: null },
    );
    setAttempt((value) => value + 1);
  }, []);

  function continueToReview() {
    if (step.kind !== "sockets" || !choices || socketsLeft !== 0) return;
    setError(null);
    setStep({
      kind: "loading",
      request: updateRequest(step.preview, choices),
      choices,
    });
  }

  async function update() {
    if (step.kind !== "review" || conflictsLeft !== 0 || busy) return;
    setBusy("updating");
    setError(null);
    try {
      const result = await applyAppTemplateUpdate(
        projectId,
        install.id,
        buildApply(step.preview, step.request, step.answers),
      );
      setStep({ kind: "report", result });
      onUpdated?.();
    } catch (failure) {
      setError(
        extractErrorMessage(failure, i18nT("The app could not be updated.")),
      );
    } finally {
      setBusy(null);
    }
  }

  async function openAndFinish(fitPrompt: string) {
    if (busy) return;
    setBusy("opening");
    setError(null);
    try {
      const conversation = await openWorkspaceInNewChat(
        "app",
        install.app_workspace_id,
        "build",
      );
      onClose();
      navigate(fitConversationPath(conversation, fitPrompt), {
        state: handedPrompt(fitPrompt),
      });
    } catch (failure) {
      setError(
        extractErrorMessage(failure, i18nT("The app could not be opened.")),
      );
      setBusy(null);
    }
  }

  const versions = i18nT("Version {value0} to version {value1} of {value2}.", {
    value0: install.version ?? "",
    value1: install.latest_version ?? "",
    value2: install.template_name ?? "",
  });
  const description: Record<Step["kind"], string> = {
    loading: versions,
    sockets: i18nT(
      "This version adds record or link types. Match each to one in your project, add it, or leave it empty.",
    ),
    review: i18nT(
      "Review what changes. Your own edits are kept unless you choose otherwise.",
    ),
    report: i18nT("Updated to version {value0}.", {
      value0: step.kind === "report" ? step.result.to_version : "",
    }),
  };

  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next && !busy) onClose();
      }}
    >
      <DialogContent
        className="flex h-[min(85dvh,44rem)] flex-col gap-0 overflow-hidden p-0 sm:max-w-3xl"
        data-testid="update-app-template-dialog"
      >
        <DialogHeader className="shrink-0 border-b border-border/60 px-6 pt-5 pb-3 pr-12">
          <div className="flex min-w-0 items-center gap-1">
            {step.kind === "review" && step.choices !== null ? (
              <IconAction
                label={i18nT("Back to the new types")}
                size="compact"
                disabled={busy !== null}
                onClick={() =>
                  setStep({
                    kind: "sockets",
                    preview: step.preview,
                    choices: step.choices,
                  })
                }
              >
                <IconArrowLeft size={16} />
              </IconAction>
            ) : null}
            <DialogTitle className="min-w-0 break-words [overflow-wrap:anywhere]">
              {i18nT("Update {value0}", { value0: install.app_name })}
            </DialogTitle>
          </div>
          <DialogDescription>{description[step.kind]}</DialogDescription>
        </DialogHeader>

        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
          {step.kind === "loading" ? (
          loadError !== null ? (
            <LoadFailure message={loadError} onRetry={reviewAgain} />
          ) : (
            <SkeletonRows label={i18nT("Comparing versions")} count={4} />
          )
        ) : null}

        {step.kind === "sockets" ? (
          ontology.error !== null ? (
            <LoadFailure
              message={i18nT(
                "Your project's types could not be loaded: {value0}",
                { value0: ontology.error },
              )}
              onRetry={() => setOntologyAttempt((value) => value + 1)}
            />
          ) : target && choices ? (
            <SocketBindingForm
              template={step.preview.new_sockets}
              ontology={target}
              choices={choices}
              disabled={busy !== null}
              endTitles={establishedEndTitles(step.preview)}
              onChange={(next) => setStep({ ...step, choices: next })}
            />
          ) : (
            <SkeletonRows
              label={i18nT("Loading your project's types")}
              count={3}
            />
          )
        ) : null}

        {step.kind === "review" ? (
          <div className="flex flex-col gap-4">
            <UpdateConflicts
              preview={step.preview}
              answers={step.answers}
              disabled={busy !== null}
              onChange={(answers) => setStep({ ...step, answers })}
            />
            <UpdateChanges preview={step.preview} />
          </div>
        ) : null}

        {step.kind === "report" ? (
          <UpdateReportView result={step.result} />
        ) : null}
        </div>

        {error ? (
          <div className="shrink-0 px-6 pb-3">
            <ErrorNote>{error}</ErrorNote>
          </div>
        ) : null}

        <DialogFooter className="shrink-0 items-center border-t border-border/60 px-6 py-3">
          {socketsLeft !== null && socketsLeft > 0 ? (
            <span className="mr-auto text-label text-muted-foreground">
              {socketsLeft === 1
                ? i18nT("1 left to answer")
                : i18nT("{value0} left to answer", { value0: socketsLeft })}
            </span>
          ) : null}
          {conflictsLeft !== null && conflictsLeft > 0 ? (
            <span
              className="mr-auto text-label text-muted-foreground"
              data-testid="update-conflicts-left"
            >
              {conflictsLeft === 1
                ? i18nT("1 conflict to resolve")
                : i18nT("{value0} conflicts to resolve", {
                    value0: conflictsLeft,
                  })}
            </span>
          ) : null}
          {step.kind === "report" ? (
            step.result.fit_prompt ? (
              <Button
                size="sm"
                disabled={busy !== null}
                onClick={() => void openAndFinish(step.result.fit_prompt!)}
              >
                {busy === "opening" ? (
                  <IconLoader2 size={14} className="animate-spin" />
                ) : null}
                {i18nT("Open app and finish with the agent")}
              </Button>
            ) : (
              <Button size="sm" onClick={onClose}>
                {i18nT("Done")}
              </Button>
            )
          ) : (
            <>
              <Button
                size="sm"
                variant="ghost"
                onClick={onClose}
                disabled={busy !== null}
              >
                {i18nT("Cancel")}
              </Button>
              {step.kind === "review" && error !== null ? (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={reviewAgain}
                  disabled={busy !== null}
                >
                  {i18nT("Review again")}
                </Button>
              ) : null}
              {step.kind === "sockets" ? (
                <Button
                  size="sm"
                  onClick={continueToReview}
                  disabled={socketsLeft !== 0}
                >
                  {i18nT("Continue")}
                </Button>
              ) : null}
              {step.kind === "review" ? (
                <Button
                  size="sm"
                  onClick={() => void update()}
                  disabled={busy !== null || conflictsLeft !== 0}
                  data-testid="update-app-template-apply"
                >
                  {busy === "updating" ? (
                    <IconLoader2 size={14} className="animate-spin" />
                  ) : null}
                  {busy === "updating" ? i18nT("Updating…") : i18nT("Update")}
                </Button>
              ) : null}
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
