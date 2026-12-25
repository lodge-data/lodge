import { useEditorSession } from "@/hooks/useEditorSession";
import { IconPencil } from "@tabler/icons-react";
import { type FormEvent, useState } from "react";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { showErrorToast } from "@/lib/toastBus";
import type { SourceWritebackOutcome } from "@/modules/tabular-ontology/sourceWriteback";
import { LockedFieldEdit } from "./LockedFieldEdit";
import { recordValueChange, replacesValue } from "./recordValueChange";
import {
  announceSavedEdit,
  refusedEditMessage,
  sourceWritebackOutcomes,
} from "./sourceWritebackFeedback";
import { StructuredValueEditor } from "./StructuredValueEditor";

/** Why a property's value is being replaced: only the person knows. */
type ReplacementKind = "correction" | "change";

export type EditableEntityProfileField =
  | { kind: "display_name"; value: string }
  | { kind: "summary"; value: string }
  | { kind: "aliases"; value: string[] }
  | { kind: "property"; name: string; value: unknown };

export function EntityProfileFieldEditor({
  entityId,
  field,
  onSaved,
  className,
  projectId,
  lockedReason,
}: {
  entityId: string;
  field: EditableEntityProfileField;
  onSaved: () => void | Promise<void>;
  className?: string;
  /** Needed to record that a property's value changed over time. */
  projectId?: string;
  /** Why the field's source cannot take an edit: shown read-only with this reason. */
  lockedReason?: string;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<unknown>(field.value);
  const [saving, setSaving] = useState(false);
  const [kind, setKind] = useState<ReplacementKind | null>(null);
  const [changedOn, setChangedOn] = useState("");
  const [oldSince, setOldSince] = useState("");
  const [refusal, setRefusal] = useState<string | null>(null);
  const label = fieldLabel(field);
  const replacing =
    field.kind === "property" && replacesValue(field.value, draft);
  const canRecordChange = Boolean(projectId);

  useEditorSession(
    open,
    JSON.stringify([
      projectId,
      entityId,
      field.kind,
      field.kind === "property" ? field.name : null,
    ]),
    () => {
      setDraft(field.value);
      setKind(null);
      setChangedOn("");
      setOldSince("");
      setRefusal(null);
    },
  );

  async function save(event: FormEvent) {
    event.preventDefault();
    if (field.kind === "display_name" && !String(draft).trim()) {
      showErrorToast("Name is required");
      return;
    }
    if (replacing && kind === null) {
      showErrorToast(
        "Say whether the old value was a mistake or the fact changed",
      );
      return;
    }
    setSaving(true);
    setRefusal(null);
    try {
      let outcomes: SourceWritebackOutcome[];
      if (field.kind === "property" && replacing && kind === "change") {
        outcomes = await recordValueChange({
          projectId: projectId!,
          entityId,
          property: field.name,
          newValue: draft,
          changedOn,
          previousSince: oldSince || null,
        });
      } else {
        const payload =
          field.kind === "property"
            ? {
                properties: { [field.name]: draft },
                ...(replacing ? { corrects: [field.name] } : {}),
              }
            : field.kind === "aliases"
              ? { aliases: draft }
              : { [field.kind]: String(draft) };
        const response = await apiFetch<unknown>(
          `/ontology/entities/${entityId}/profile`,
          { method: "PATCH", body: JSON.stringify(payload) },
        );
        outcomes = sourceWritebackOutcomes(response);
      }
      await onSaved();
      announceSavedEdit(
        defineSourceText("Entity value saved with provenance."),
        outcomes,
      );
      setOpen(false);
    } catch (error) {
      const refused = refusedEditMessage(error);
      if (refused) {
        setRefusal(refused);
        return;
      }
      showErrorToast(
        error instanceof Error ? error.message : "Could not save entity value",
      );
    } finally {
      setSaving(false);
    }
  }

  if (lockedReason) {
    return (
      <LockedFieldEdit
        label={label}
        reason={lockedReason}
        className={className}
      />
    );
  }

  const trigger = (
    <Button
      type="button"
      variant="ghost"
      size="icon-sm"
      className={className}
      aria-label={i18nT("Edit {value0}", { value0: label })}
      onClick={() => {
        setDraft(field.value);
        setKind(null);
        setChangedOn("");
        setOldSince("");
        setRefusal(null);
        setOpen(true);
      }}
    >
      <IconPencil className="size-3.5" aria-hidden />
    </Button>
  );

  return (
    <>
      <LightweightTooltip
        label={defineSourceText("Edit {value0}", { value0: label })}
      >
        {trigger}
      </LightweightTooltip>
      <Dialog open={open} onOpenChange={setOpen}>
        {open ? (
          <DialogContent className="sm:max-w-2xl">
            <form onSubmit={save}>
              <DialogHeader>
                <DialogTitle>
                  {i18nT("Edit {value0}", { value0: label })}
                </DialogTitle>
                <DialogDescription>
                  {i18nT(
                    "This saves a manual assertion and records who changed it, when, and what value it replaced.",
                  )}
                </DialogDescription>
              </DialogHeader>
              <div className="mt-4">
                {field.kind === "display_name" ? (
                  <Input
                    autoFocus
                    required
                    maxLength={512}
                    value={String(draft)}
                    onChange={(event) => setDraft(event.target.value)}
                    aria-label={i18nT("Name")}
                  />
                ) : field.kind === "summary" ? (
                  <textarea
                    autoFocus
                    maxLength={4000}
                    rows={6}
                    value={String(draft)}
                    onChange={(event) => setDraft(event.target.value)}
                    aria-label={i18nT("Summary")}
                    className="w-full resize-y rounded border border-input bg-background px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  />
                ) : field.kind === "aliases" ? (
                  <StructuredValueEditor value={draft} onChange={setDraft} />
                ) : (
                  <StructuredValueEditor value={draft} onChange={setDraft} />
                )}
              </div>
              {replacing ? (
                <fieldset
                  className="mt-4 grid gap-2 rounded-md border border-border p-3 text-sm"
                  data-testid="replacement-kind"
                >
                  <legend className="px-1 text-xs font-medium">
                    {i18nT("This replaces a different value. Which is it?")}
                  </legend>
                  <label className="flex items-start gap-2">
                    <input
                      type="radio"
                      name="replacement-kind"
                      checked={kind === "correction"}
                      onChange={() => setKind("correction")}
                    />
                    <span>
                      {i18nT("The old value was a mistake")}
                      <span className="block text-xs text-muted-foreground">
                        {i18nT(
                          "It is replaced, and the edit is recorded as a correction.",
                        )}
                      </span>
                    </span>
                  </label>
                  <label className="flex items-start gap-2">
                    <input
                      type="radio"
                      name="replacement-kind"
                      checked={kind === "change"}
                      disabled={!canRecordChange}
                      onChange={() => setKind("change")}
                    />
                    <span>
                      {i18nT("It changed over time")}
                      <span className="block text-xs text-muted-foreground">
                        {i18nT(
                          "Both values are kept with their dates, and this property becomes time-varying for every record of this type.",
                        )}
                      </span>
                    </span>
                  </label>
                  {kind === "change" ? (
                    <div className="grid gap-2 pl-6 sm:grid-cols-2">
                      <label className="grid gap-1 text-xs text-muted-foreground">
                        {i18nT("When it changed")}
                        <Input
                          type="date"
                          required
                          value={changedOn}
                          onChange={(event) => setChangedOn(event.target.value)}
                        />
                      </label>
                      <label className="grid gap-1 text-xs text-muted-foreground">
                        {i18nT("When the old value started (if known)")}
                        <Input
                          type="date"
                          value={oldSince}
                          max={changedOn || undefined}
                          onChange={(event) => setOldSince(event.target.value)}
                        />
                      </label>
                      <p className="text-xs text-muted-foreground sm:col-span-2">
                        {oldSince
                          ? i18nT(
                              "The old value is kept from that day until the change.",
                            )
                          : i18nT(
                              "Without a start date, the old value is kept as holding the day before the change.",
                            )}
                      </p>
                    </div>
                  ) : null}
                </fieldset>
              ) : null}
              {refusal ? (
                <p
                  role="alert"
                  className="mt-4 rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm text-destructive"
                  data-testid="source-writeback-refusal"
                >
                  {refusal}
                </p>
              ) : null}
              <DialogFooter className="mt-6">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={saving}
                  onClick={() => setOpen(false)}
                >
                  {i18nT("Cancel")}
                </Button>
                <Button
                  type="submit"
                  size="sm"
                  disabled={
                    saving ||
                    (replacing && kind === null) ||
                    (replacing && kind === "change" && !changedOn)
                  }
                >
                  {saving ? i18nT("Saving...") : i18nT("Save")}
                </Button>
              </DialogFooter>
            </form>
          </DialogContent>
        ) : null}
      </Dialog>
    </>
  );
}

function fieldLabel(field: EditableEntityProfileField): string {
  if (field.kind === "display_name") return defineSourceText("name");
  if (field.kind === "summary") return defineSourceText("summary");
  if (field.kind === "aliases") return defineSourceText("aliases");
  return field.name
    .replace(/_/g, " ")
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .replace(/\b\w/g, (character) => character.toUpperCase());
}
