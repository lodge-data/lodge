import { IconLink } from "@tabler/icons-react";
import { useState } from "react";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import { useI18n } from "@/lib/i18n";
import { showSuccessToast } from "@/lib/toastBus";
import { LinkKindList } from "./LinkKindList";
import { LinkRecordSearch, type LinkSearchRecord } from "./LinkRecordSearch";
import {
  linkErrorMessage,
  linkRecordBody,
  type LinkKindChoice,
} from "./linkRecordModel";
import { useLinkRecordOptions, useOtherSideKinds } from "./useLinkRecordOptions";

/**
 * "Link to record": pick a link kind this record can take part in, find the
 * record on the other side (in this project or the project that kind names),
 * and save the link by hand.
 */
export function EntityLinkRecordButton({
  projectId,
  recordId,
  recordName,
  recordType,
  onLinked,
}: {
  projectId: string | undefined;
  recordId: string | undefined;
  recordName: string;
  recordType: string;
  onLinked: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  const [step, setStep] = useState(0);
  const [choice, setChoice] = useState<LinkKindChoice | null>(null);
  const [other, setOther] = useState<LinkSearchRecord | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const options = useLinkRecordOptions(projectId ?? "", recordType, open && !!projectId);
  const otherKinds = useOtherSideKinds(open ? choice : null);

  if (!projectId || !recordId) return null;
  const steps = [i18nT("Link kind"), i18nT("Record"), i18nT("Review")] as const;
  const otherProject = choice ? options.projectName(choice.otherProjectId) : "";

  function reset(next: boolean) {
    setOpen(next);
    if (!next) {
      setStep(0);
      setChoice(null);
      setOther(null);
      setError(null);
    }
  }

  async function submit() {
    if (!choice || !other || !projectId || !recordId) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch("/ontology/relationships", {
        method: "POST",
        body: JSON.stringify(linkRecordBody(projectId, choice, recordId, other.id)),
      });
      showSuccessToast(
        i18nT("Linked {record} to {other}", {
          record: recordName,
          other: other.canonical_name,
        }),
      );
      reset(false);
      onLinked();
    } catch (cause) {
      setError(linkErrorMessage(cause));
    } finally {
      setBusy(false);
    }
  }

  const canContinue =
    step === 0
      ? choice !== null && options.canReadOther(choice)
      : step === 1
        ? other !== null
        : choice !== null && other !== null;

  return (
    <>
      <Button
        variant="outline"
        size="sm"
        onClick={() => setOpen(true)}
        data-testid="entity-link-record"
      >
        <IconLink className="size-3.5" aria-hidden />
        {i18nT("Link to record")}
      </Button>
      <ConfigurationWalkthrough
        open={open}
        onOpenChange={reset}
        title={i18nT("Link {record} to another record", { record: recordName })}
        steps={steps}
        step={step}
        error={error}
        busy={busy}
        canContinue={canContinue}
        onBack={() => {
          setError(null);
          setStep((current) => Math.max(0, current - 1));
        }}
        onContinue={() => {
          setError(null);
          setStep((current) => current + 1);
        }}
        onSubmit={() => void submit()}
        submitLabel={i18nT("Save link")}
        submitIcon={<IconLink className="h-4 w-4" aria-hidden />}
        submitTestId="entity-link-record-save"
      >
        {step === 0 ? (
          <LinkKindList
            recordType={recordType}
            options={options}
            selected={choice}
            onSelect={(next) => {
              if (next.key !== choice?.key) setOther(null);
              setChoice(next);
            }}
          />
        ) : null}
        {step === 1 && choice ? (
          otherKinds.loading ? (
            <div
              role="status"
              className="space-y-2"
              aria-label={i18nT("Loading kinds")}
            >
              <Skeleton className="h-9" />
              <Skeleton className="h-24" />
            </div>
          ) : (
            <div className="space-y-2">
              <p className="text-xs text-muted-foreground">
                {choice.otherEntityType === "*"
                  ? i18nT("Find any record in {project}.", { project: otherProject })
                  : i18nT("Find a {kind} record in {project}.", {
                      kind: choice.otherEntityType,
                      project: otherProject,
                    })}
              </p>
              {otherKinds.error ? (
                <p className="text-xs text-destructive" role="alert">
                  {i18nT("Narrower kinds could not be loaded, so only {kind} records are searched: {error}", {
                    kind: choice.otherEntityType,
                    error: otherKinds.error,
                  })}
                </p>
              ) : null}
              <LinkRecordSearch
                projectId={choice.otherProjectId}
                projectName={otherProject}
                kinds={otherKinds.kinds}
                excludeId={recordId}
                selected={other}
                onSelect={setOther}
              />
            </div>
          )
        ) : null}
        {step === 2 && choice && other ? (
          <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-2 text-sm">
            <dt className="text-muted-foreground">{i18nT("From")}</dt>
            <dd className="break-words">
              {choice.role === "from" ? recordName : other.canonical_name}
            </dd>
            <dt className="text-muted-foreground">{i18nT("Link kind")}</dt>
            <dd className="break-words">
              {choice.linkType.display_name || choice.linkType.name}
            </dd>
            <dt className="text-muted-foreground">{i18nT("To")}</dt>
            <dd className="break-words">
              {choice.role === "from" ? other.canonical_name : recordName}
            </dd>
            <dt className="text-muted-foreground">{i18nT("Other record")}</dt>
            <dd className="break-words">
              {i18nT("{kind} in {project}", {
                kind: other.entity_type,
                project: otherProject,
              })}
            </dd>
          </dl>
        ) : null}
      </ConfigurationWalkthrough>
    </>
  );
}
