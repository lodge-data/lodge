import { useCallback, useMemo, useState } from "react";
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
  installAppTemplate,
  type AppTemplate,
  type AppTemplateInstallReport,
} from "./api";
import {
  buildInstallRequest,
  initialChoices,
  unansweredSockets,
  type BindingChoices,
} from "./bindingForm";
import { fitConversationPath } from "./installReport";
import { InstallReportView } from "./InstallReportView";
import { LoadFailure } from "./LoadFailure";
import { SocketBindingForm } from "./SocketBindingForm";
import { loadTargetOntology } from "./targetOntology";
import { TemplateDetail } from "./TemplateDetail";
import { TemplateStore } from "./TemplateStore";
import { useAppTemplateCatalog } from "./useAppTemplateCatalog";
import { handedPrompt } from "@/modules/research-agent/handedPrompt";

type Step =
  | { kind: "pick" }
  | { kind: "detail"; template: AppTemplate }
  /** ``choices`` is ``null`` until the installer changes an answer; until
   *  then the form shows the suggestions for the project's types. */
  | { kind: "bind"; template: AppTemplate; choices: BindingChoices | null }
  | { kind: "report"; template: AppTemplate; report: AppTemplateInstallReport };

/**
 * Installs an app template into a project: browse the store, read one
 * template's listing, answer each of its record and link types, install, then
 * open the app in a new chat with the fit prompt as the first message.
 */
export function InstallAppTemplateDialog({
  projectId,
  folderId,
  initialTemplate,
  onClose,
  onInstalled,
}: {
  projectId: string;
  /** The Library folder being browsed, where the installed app is placed. */
  folderId?: string;
  /** Opens on this template's listing, picked on the App store page, instead
   *  of the store. Going back from the listing closes the dialog. */
  initialTemplate?: AppTemplate;
  onClose: () => void;
  /** Runs once the install has committed, before the app opens. */
  onInstalled?: () => void;
}) {
  const { t: i18nT } = useI18n();
  const navigate = useNavigate();
  // Each load has its own attempt in its key, so a retry refetches only
  // that load and shows it loading again.
  const catalog = useAppTemplateCatalog(initialTemplate ? null : projectId);
  const [ontologyAttempt, setOntologyAttempt] = useState(0);
  const ontology = usePolledFetch(
    `${projectId}:${ontologyAttempt}`,
    (signal) => loadTargetOntology(projectId, signal),
    null,
  );
  const [step, setStep] = useState<Step>(
    initialTemplate
      ? { kind: "detail", template: initialTemplate }
      : { kind: "pick" },
  );
  const [busy, setBusy] = useState<"installing" | "opening" | null>(null);
  const [error, setError] = useState<string | null>(null);

  const retryOntology = useCallback(
    () => setOntologyAttempt((value) => value + 1),
    [],
  );

  const pick = (template: AppTemplate) => {
    setError(null);
    setStep({ kind: "detail", template });
  };

  const startBinding = (template: AppTemplate) => {
    setError(null);
    setStep({ kind: "bind", template, choices: null });
  };

  const back = () => {
    setError(null);
    if (step.kind === "detail" && initialTemplate) {
      onClose();
      return;
    }
    setStep(
      step.kind === "bind"
        ? { kind: "detail", template: step.template }
        : { kind: "pick" },
    );
  };

  const target = ontology.data;
  const choices = useMemo(
    () =>
      step.kind === "bind" && target
        ? (step.choices ?? initialChoices(step.template, target))
        : null,
    [step, target],
  );
  const remaining =
    step.kind === "bind" && choices && target
      ? unansweredSockets(step.template, choices, target).length
      : null;

  async function install() {
    if (step.kind !== "bind" || !choices || remaining !== 0 || busy) return;
    setBusy("installing");
    setError(null);
    try {
      const report = await installAppTemplate(
        projectId,
        step.template.id,
        buildInstallRequest(step.template, choices),
        folderId,
      );
      setStep({ kind: "report", template: step.template, report });
      onInstalled?.();
    } catch (failure) {
      setError(
        extractErrorMessage(
          failure,
          i18nT("The template could not be installed."),
        ),
      );
    } finally {
      setBusy(null);
    }
  }

  async function openAndFit() {
    if (step.kind !== "report" || busy) return;
    setBusy("opening");
    setError(null);
    try {
      const conversation = await openWorkspaceInNewChat(
        "app",
        step.report.app_workspace_id,
        "build",
      );
      onClose();
      navigate(fitConversationPath(conversation, step.report.fit_prompt), {
        state: handedPrompt(step.report.fit_prompt),
      });
    } catch (failure) {
      setError(
        extractErrorMessage(failure, i18nT("The app could not be opened.")),
      );
      setBusy(null);
    }
  }

  const description: Record<Step["kind"], string> = {
    pick: i18nT(
      "Apps others have built, ready to install into this project and fit to your own types.",
    ),
    detail: i18nT("See what it does and what it needs before you install."),
    bind: i18nT(
      "Match each of the template's types to one in your project, add it, or leave it empty.",
    ),
    report: i18nT(
      "Installed. Open the app and the agent fits the rest to your project.",
    ),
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
        data-testid="install-app-template-dialog"
      >
        <DialogHeader className="shrink-0 border-b border-border/60 px-6 pt-5 pb-3 pr-12">
          <div className="flex min-w-0 items-center gap-1">
            {step.kind === "detail" || step.kind === "bind" ? (
              <IconAction
                label={
                  step.kind === "bind"
                    ? i18nT("Back to the template")
                    : i18nT("Back to apps")
                }
                size="compact"
                disabled={busy !== null}
                onClick={back}
              >
                <IconArrowLeft size={16} />
              </IconAction>
            ) : null}
            <DialogTitle className="min-w-0 break-words [overflow-wrap:anywhere]">
              {step.kind === "pick" ? i18nT("App store") : step.template.name}
            </DialogTitle>
          </div>
          <DialogDescription>{description[step.kind]}</DialogDescription>
        </DialogHeader>

        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
          {step.kind === "pick" ? (
            <TemplateStore
              projectId={projectId}
              templates={catalog.templates}
              error={catalog.error}
              onRetry={catalog.retry}
              onPick={pick}
            />
          ) : null}

        {step.kind === "detail" ? (
          <TemplateDetail projectId={projectId} template={step.template} />
        ) : null}

        {step.kind === "bind" ? (
          ontology.error !== null ? (
            <LoadFailure
              message={i18nT(
                "Your project's types could not be loaded: {value0}",
                {
                  value0: ontology.error,
                },
              )}
              onRetry={retryOntology}
            />
          ) : target && choices ? (
            <SocketBindingForm
              template={step.template}
              ontology={target}
              choices={choices}
              disabled={busy !== null}
              onChange={(next) => setStep({ ...step, choices: next })}
            />
          ) : (
            <SkeletonRows
              label={i18nT("Loading your project's types")}
              count={3}
            />
          )
        ) : null}

        {step.kind === "report" ? (
          <InstallReportView report={step.report} />
        ) : null}
        </div>

        {error ? (
          <div className="shrink-0 px-6 pb-3">
            <ErrorNote>{error}</ErrorNote>
          </div>
        ) : null}

        <DialogFooter className="shrink-0 items-center border-t border-border/60 px-6 py-3">
          {remaining !== null && remaining > 0 ? (
            <span
              className="mr-auto text-label text-muted-foreground"
              data-testid="install-remaining"
            >
              {remaining === 1
                ? i18nT("1 left to answer")
                : i18nT("{value0} left to answer", { value0: remaining })}
            </span>
          ) : null}
          {step.kind === "report" ? (
            <Button
              size="sm"
              onClick={() => void openAndFit()}
              disabled={busy !== null}
            >
              {busy === "opening" ? (
                <IconLoader2 size={14} className="animate-spin" />
              ) : null}
              {i18nT("Open app and fit it")}
            </Button>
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
              {step.kind === "detail" ? (
                <Button
                  size="sm"
                  onClick={() => startBinding(step.template)}
                  data-testid="app-template-get"
                >
                  {i18nT("Install")}
                </Button>
              ) : null}
              {step.kind === "bind" ? (
                <Button
                  size="sm"
                  onClick={() => void install()}
                  disabled={busy !== null || remaining !== 0}
                >
                  {busy === "installing" ? (
                    <IconLoader2 size={14} className="animate-spin" />
                  ) : null}
                  {busy === "installing"
                    ? i18nT("Installing…")
                    : i18nT("Install")}
                </Button>
              ) : null}
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
