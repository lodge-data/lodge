import { useState } from "react";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { defineSourceText, useI18n } from "@/lib/i18n";

export interface EntityMediaUploadValues {
  caption: string;
  capturedAt: string;
  sourceLabel: string;
  sourceClass: "observed" | "imported" | "inferred" | "simulated";
  role: "single" | "before" | "after" | "preview";
  collectionId: string;
}

const FIELD_CLASS =
  "h-8 w-full rounded border border-input bg-background px-2 text-xs text-foreground outline-none focus:border-ring";

export function EntityMediaUploadDialog({
  file,
  busy,
  onClose,
  onSubmit,
}: {
  file: File | null;
  busy: boolean;
  onClose: () => void;
  onSubmit: (values: EntityMediaUploadValues) => void;
}) {
  const { t: i18nT } = useI18n();
  const [values, setValues] = useState<EntityMediaUploadValues>(() =>
    initialValues(),
  );

  const isVideo = file?.type.startsWith("video/") ?? false;
  const isDocument = file?.type === "application/pdf";
  const mediaLabel = isVideo ? defineSourceText("video") : isDocument ? "document" : defineSourceText("image");
  const supportsComparison = !isVideo && !isDocument;
  const selectedRole =
    !supportsComparison && (values.role === "before" || values.role === "after")
      ? "single"
      : values.role;
  const comparisonRole = selectedRole === "before" || selectedRole === "after";
  return (
    <Dialog
      open={file !== null}
      onOpenChange={(open) => !open && !busy && onClose()}
    >
      <DialogContent className="p-3 sm:max-w-md">
        <DialogHeader className="pr-8">
          <DialogTitle className="truncate text-sm">
            {i18nT("Attach operational {value0}", { value0: mediaLabel })}
          </DialogTitle>
          <DialogDescription className="truncate text-xs">
            {file?.name ?? i18nT("Media evidence")}
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-2 py-1">
          <Field label={defineSourceText("Caption")}>
            <input
              className={FIELD_CLASS}
              value={values.caption}
              maxLength={2000}
              placeholder={i18nT("What the {value0} shows", {
                value0: mediaLabel,
              })}
              onChange={(event) =>
                setValues({ ...values, caption: event.target.value })
              }
            />
          </Field>
          <div className="grid grid-cols-2 gap-2">
            <Field label={defineSourceText("Captured")}>
              <input
                className={FIELD_CLASS}
                type="datetime-local"
                value={values.capturedAt}
                onChange={(event) =>
                  setValues({ ...values, capturedAt: event.target.value })
                }
              />
            </Field>
            <Field label={defineSourceText("Evidence type")}>
              <select
                className={FIELD_CLASS}
                value={values.sourceClass}
                onChange={(event) =>
                  setValues({
                    ...values,
                    sourceClass: event.target
                      .value as EntityMediaUploadValues["sourceClass"],
                  })
                }
              >
                <option value="observed">{i18nT("Observed")}</option>
                <option value="imported">{i18nT("Imported")}</option>
                <option value="inferred">{i18nT("Inferred")}</option>
                <option value="simulated">{i18nT("Simulated")}</option>
              </select>
            </Field>
          </div>
          <Field label={defineSourceText("Source")}>
            <input
              className={FIELD_CLASS}
              value={values.sourceLabel}
              maxLength={300}
              placeholder={i18nT("Sensor, operator, provider, or collection")}
              onChange={(event) =>
                setValues({ ...values, sourceLabel: event.target.value })
              }
            />
          </Field>
          <div className="grid grid-cols-2 gap-2">
            <Field label={defineSourceText("Use")}>
              <select
                className={FIELD_CLASS}
                value={selectedRole}
                onChange={(event) =>
                  setValues({
                    ...values,
                    role: event.target.value as EntityMediaUploadValues["role"],
                  })
                }
              >
                <option value="single">{i18nT("Observation")}</option>
                <option value="before" disabled={!supportsComparison}>
                  {i18nT("Before")}
                </option>
                <option value="after" disabled={!supportsComparison}>
                  {i18nT("After")}
                </option>
                <option value="preview">{i18nT("Model preview")}</option>
              </select>
            </Field>
            <Field label={defineSourceText("Comparison")}>
              <input
                className={FIELD_CLASS}
                value={values.collectionId}
                maxLength={120}
                disabled={!comparisonRole}
                placeholder={
                  comparisonRole
                    ? i18nT("Shared comparison name")
                    : i18nT("Not required")
                }
                onChange={(event) =>
                  setValues({ ...values, collectionId: event.target.value })
                }
              />
            </Field>
          </div>
        </div>
        <DialogFooter className="gap-1 sm:gap-1">
          <Button
            type="button"
            size="sm"
            variant="ghost"
            disabled={busy}
            onClick={onClose}
          >
            {i18nT("Cancel")}
          </Button>
          <Button
            type="button"
            size="sm"
            disabled={busy || (comparisonRole && !values.collectionId.trim())}
            onClick={() =>
              onSubmit({
                ...values,
                role: selectedRole,
                collectionId: comparisonRole ? values.collectionId : "",
              })
            }
          >
            {busy ? i18nT("Attaching…") : i18nT("Attach")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="grid min-w-0 gap-1 text-caption font-medium text-muted-foreground">
      {label}
      {children}
    </label>
  );
}

function initialValues(): EntityMediaUploadValues {
  const now = new Date();
  now.setMinutes(now.getMinutes() - now.getTimezoneOffset());
  return {
    caption: "",
    capturedAt: now.toISOString().slice(0, 16),
    sourceLabel: "",
    sourceClass: "observed",
    role: "single",
    collectionId: "",
  };
}
