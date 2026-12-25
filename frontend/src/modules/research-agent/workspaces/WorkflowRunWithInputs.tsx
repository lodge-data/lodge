import { IconForms, IconLoader2, IconPlayerPlay } from "@tabler/icons-react";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { ApiRequestError } from "@/api/client";
import { Button } from "@/components/ui/button";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { defineSourceText, useI18n } from "@/lib/i18n";
import {
  startManagedPipelineTriggerRun,
  type ManagedPipelineRunRead,
} from "@/modules/pipelines/api";
import { InspectorConfigFields } from "@/modules/pipelines/inspectors/InspectorConfigForm";

import {
  cleanTriggerInputs,
  initialTriggerInputs,
  missingRequiredInputs,
  type TriggerInputForm,
} from "./workflowTriggerInputs";

/** Toolbar action that starts a webhook-triggered pipeline from a form. */
export function WorkflowRunWithInputs({
  definitionId,
  projectId,
  forms,
  onStarted,
}: {
  definitionId: string;
  projectId: string;
  forms: TriggerInputForm[];
  onStarted: (run: ManagedPipelineRunRead) => void;
}) {
  const [open, setOpen] = useState(false);
  if (forms.length === 0) return null;
  return (
    <>
      <CompactIconButton
        label={defineSourceText("Run with inputs")}
        tooltip={defineSourceText("Fill in the values this pipeline's trigger expects, then run it")}
        variant="outline"
        onClick={() => setOpen(true)}
      >
        <IconForms className="h-4 w-4" />
      </CompactIconButton>
      {open ? (
        <RunWithInputsDialog
          definitionId={definitionId}
          projectId={projectId}
          forms={forms}
          onClose={() => setOpen(false)}
          onStarted={onStarted}
        />
      ) : null}
    </>
  );
}

function newEventId() {
  return `form-${crypto.randomUUID()}`;
}

function RunWithInputsDialog({
  definitionId,
  projectId,
  forms,
  onClose,
  onStarted,
}: {
  definitionId: string;
  projectId: string;
  forms: TriggerInputForm[];
  onClose: () => void;
  onStarted: (run: ManagedPipelineRunRead) => void;
}) {
  const { t: i18nT } = useI18n();
  const [formIndex, setFormIndex] = useState(0);
  const form = forms[Math.min(formIndex, forms.length - 1)];
  const [values, setValues] = useState<Record<string, unknown>>(() =>
    initialTriggerInputs(form.schema),
  );
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // One idempotency key per attempt: a retried request after a dropped
  // response returns the run it already started instead of a second one.
  const eventId = useRef(newEventId());

  const missing = missingRequiredInputs(form.schema, values);
  const blocked = form.unsupportedRequired.length > 0;
  const hasFields = Object.keys(form.schema.properties ?? {}).length > 0;

  function chooseForm(index: number) {
    setFormIndex(index);
    setValues(initialTriggerInputs(forms[index].schema));
    setError(null);
  }

  async function start() {
    setStarting(true);
    setError(null);
    try {
      const run = await startManagedPipelineTriggerRun(
        definitionId,
        form.trigger.trigger_key,
        { payload: cleanTriggerInputs(values), event_id: eventId.current },
      );
      onStarted(run);
      toast.success(i18nT("Pipeline run started"));
      onClose();
    } catch (exc) {
      // The server answered, so this attempt is settled; the next one is new.
      if (exc instanceof ApiRequestError && exc.status > 0) {
        eventId.current = newEventId();
      }
      setError(exc instanceof Error ? exc.message : i18nT("Failed to start run"));
    } finally {
      setStarting(false);
    }
  }

  return (
    <Dialog open onOpenChange={(next) => (next ? null : onClose())}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{i18nT("Run with inputs")}</DialogTitle>
          <DialogDescription>
            {i18nT("Starts a live run, the same as when {value0} fires.", {
              value0: form.trigger.display_name,
            })}
          </DialogDescription>
        </DialogHeader>
        <div className="max-h-[60vh] min-w-0 space-y-4 overflow-y-auto text-xs">
          {forms.length > 1 ? (
            <select
              aria-label={i18nT("Trigger")}
              value={formIndex}
              onChange={(event) => chooseForm(Number(event.target.value))}
              className="h-8 w-full min-w-0 rounded border border-input bg-background px-2 text-xs"
            >
              {forms.map((candidate, index) => (
                <option key={candidate.trigger.id} value={index}>
                  {candidate.trigger.display_name}
                </option>
              ))}
            </select>
          ) : null}
          {hasFields ? (
            <InspectorConfigFields
              schema={form.schema}
              value={values}
              onChange={(key, next) =>
                setValues((current) => ({ ...current, [key]: next }))
              }
              projectId={projectId}
            />
          ) : (
            <p className="text-muted-foreground">{i18nT("This trigger takes no inputs.")}</p>
          )}
          {blocked ? (
            <p role="alert" className="rounded border border-border bg-muted/40 p-2 text-muted-foreground">
              {i18nT(
                "Only the connected system can send {value0}, so this pipeline cannot be started here.",
                { value0: form.unsupportedRequired.join(", ") },
              )}
            </p>
          ) : null}
          {error ? (
            <p role="alert" className="rounded border border-destructive/30 bg-destructive/10 p-2 text-destructive">
              {error}
            </p>
          ) : null}
        </div>
        <DialogFooter>
          <Button size="sm" variant="ghost" className="h-7" onClick={onClose}>
            {i18nT("Cancel")}
          </Button>
          <Button
            size="sm"
            className="h-7"
            onClick={() => void start()}
            disabled={starting || blocked || missing.length > 0}
          >
            {starting ? (
              <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <IconPlayerPlay className="h-3.5 w-3.5" />
            )}
            {i18nT("Run")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
