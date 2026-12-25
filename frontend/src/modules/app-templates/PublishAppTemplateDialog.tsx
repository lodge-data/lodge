import { useState, type ReactNode, type FormEvent } from "react";
import { IconLoader2 } from "@tabler/icons-react";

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
import { Field, fieldClass } from "@/components/ui/field";
import { ErrorNote } from "@/components/ui/section";
import { useI18n } from "@/lib/i18n";
import { useConfirm } from "@/providers/ConfirmProvider";

import {
  APP_TEMPLATE_CATEGORIES,
  publishAppTemplate,
  unpublishAppTemplate,
  visibilityAllowed,
  type PackageReview,
  type AppTemplateCategory,
  type AppTemplatePublication,
  type AppTemplateVisibility,
} from "./api";
import { CATEGORY_LABELS } from "./storeCatalog";
import { TemplateScreenshotsField } from "./TemplateScreenshotsField";

const MAX_NAME_LENGTH = 200;

/**
 * Publishes the project as an app template, edits its catalog card, or
 * unpublishes it. Earlier installs are untouched by either.
 */
export function PublishAppTemplateDialog({
  projectId,
  appName,
  appId,
  picker,
  review,
  reviewError,
  onExtra,
  onRefresh,
  publication,
  isSystemAdmin,
  onClose,
  onChanged,
}: {
  projectId: string;
  appName: string;
  appId: string;
  picker?: ReactNode;
  review?: PackageReview;
  reviewError?: string | null;
  onExtra?: (ids: string[]) => void;
  onRefresh?: () => void;
  /** The active template row, or ``null`` when the project is not published. */
  publication: AppTemplatePublication | null;
  isSystemAdmin: boolean;
  onClose: () => void;
  onChanged: (publication: AppTemplatePublication | null) => void;
}) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [name, setName] = useState(publication?.name ?? appName);
  const [description, setDescription] = useState(
    publication?.description ?? "",
  );
  const [visibility, setVisibility] = useState<AppTemplateVisibility>(
    publication?.visibility ?? "organization",
  );
  const [category, setCategory] = useState<AppTemplateCategory | null>(
    publication?.category ?? null,
  );
  const [busy, setBusy] = useState<"publishing" | "unpublishing" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirmed, setConfirmed] = useState("");
  const trimmed = name.trim();
  const canSubmit =
    trimmed.length > 0 &&
    visibilityAllowed(visibility, isSystemAdmin) &&
    !busy &&
    !!review &&
    !reviewError &&
    !review.problems.length &&
    confirmed === review.digest;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!canSubmit || !review) return;
    setBusy("publishing");
    setError(null);
    try {
      const saved = await publishAppTemplate(projectId, {
        app_id: appId,
        additional: review.additional,
        reviewed_snapshot: review.digest,
        name: trimmed,
        description: description.trim() || null,
        visibility,
        category,
      });
      onChanged(saved);
      onClose();
    } catch (failure) {
      setError(
        extractErrorMessage(
          failure,
          i18nT("The template could not be published."),
        ),
      );
      setBusy(null);
    }
  }

  async function unpublish() {
    if (busy) return;
    const ok = await confirm({
      title: i18nT("Unpublish this template?"),
      description: i18nT(
        "No one can install it anymore. Apps already installed from it keep working.",
      ),
      confirmLabel: i18nT("Unpublish template"),
      variant: "destructive",
    });
    if (!ok) return;
    setBusy("unpublishing");
    setError(null);
    try {
      await unpublishAppTemplate(projectId, appId);
      onChanged(null);
      onClose();
    } catch (failure) {
      setError(
        extractErrorMessage(
          failure,
          i18nT("The template could not be unpublished."),
        ),
      );
      setBusy(null);
    }
  }

  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next && !busy) onClose();
      }}
    >
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-lg">
        <form
          onSubmit={(event) => void submit(event)}
          className="flex flex-col gap-4"
        >
          <DialogHeader>
            <DialogTitle>
              {publication
                ? i18nT("App template")
                : i18nT("Publish as app template")}
            </DialogTitle>
            <DialogDescription>
              {i18nT(
                "Publish this app and the definitions it needs. Project records stay here.",
              )}
              {publication
                ? ` ${i18nT("Installers get what was published. Changes you make here reach them when you publish an update.")}`
                : null}
            </DialogDescription>
          </DialogHeader>
          <fieldset disabled={!!busy}>{picker}</fieldset>
          <fieldset disabled={!!busy} className="space-y-1 text-sm">
            <legend>{i18nT("Included dependencies")}</legend>
            {reviewError && (
              <p role="alert">
                {reviewError}{" "}
                <button
                  type="button"
                  onClick={() => {
                    setConfirmed("");
                    onExtra?.([]);
                  }}
                >
                  {i18nT("Clear additional dependencies")}
                </button>
              </p>
            )}
            {review ? (
              <>
                <ul className="max-h-32 overflow-y-auto">
                  {review.items
                    .filter((i) => i.reason)
                    .map((i) => (
                      <li key={i.id}>
                        {i.name} ({i.kind}) · {i.reason}
                      </li>
                    ))}
                </ul>
                {!review.items.some((i) => i.reason) && (
                  <p>{i18nT("No required definitions found.")}</p>
                )}
                <details
                  open={
                    review.items.some(
                      (i) => i.mentioned_in_code && !i.reason,
                    ) || undefined
                  }
                >
                  <summary>{i18nT("Review runtime dependencies")}</summary>
                  <p>
                    {i18nT(
                      "If custom code chooses a definition at runtime, select it here.",
                    )}
                  </p>
                  <div className="max-h-36 overflow-y-auto">
                    {review.items
                      .filter(
                        (i) => !i.reason || review.additional.includes(i.id),
                      )
                      .map((i) => (
                        <label className="block" key={i.id}>
                          <input
                            type="checkbox"
                            checked={review.additional.includes(i.id)}
                            onChange={(e) => {
                              setConfirmed("");
                              onExtra?.(
                                e.target.checked
                                  ? [...review.additional, i.id]
                                  : review.additional.filter(
                                      (id) => id !== i.id,
                                    ),
                              );
                            }}
                          />{" "}
                          {i.name} ({i.kind}){" "}
                          {i.mentioned_in_code && i18nT("Named in app code")}
                        </label>
                      ))}
                  </div>
                </details>
                {review.problems.map((problem) => (
                  <p key={problem} role="alert">
                    {problem}
                  </p>
                ))}
                <label>
                  <input
                    type="checkbox"
                    checked={confirmed === review.digest}
                    onChange={(e) =>
                      setConfirmed(e.target.checked ? review.digest : "")
                    }
                  />{" "}
                  {i18nT("I reviewed the dependencies used by this app.")}
                </label>
              </>
            ) : (
              <p>{i18nT("Loading dependencies…")}</p>
            )}
            {(reviewError || error) && (
              <button
                type="button"
                onClick={() => {
                  setConfirmed("");
                  onRefresh?.();
                }}
              >
                {i18nT("Refresh package")}
              </button>
            )}
          </fieldset>
          <Field label={i18nT("Name")}>
            <input
              className={fieldClass}
              value={name}
              onChange={(event) => setName(event.target.value)}
              maxLength={MAX_NAME_LENGTH}
              disabled={busy !== null}
              autoFocus
            />
          </Field>
          <Field label={i18nT("Description")}>
            <textarea
              className={`${fieldClass} h-20 resize-none py-1.5`}
              value={description}
              onChange={(event) => setDescription(event.target.value)}
              disabled={busy !== null}
            />
          </Field>
          <Field label={i18nT("Category")}>
            <select
              className={fieldClass}
              value={category ?? ""}
              onChange={(event) =>
                setCategory(
                  APP_TEMPLATE_CATEGORIES.find(
                    (option) => option === event.target.value,
                  ) ?? null,
                )
              }
              disabled={busy !== null}
              data-testid="app-template-category"
            >
              <option value="">{i18nT("None")}</option>
              {APP_TEMPLATE_CATEGORIES.map((option) => (
                <option key={option} value={option}>
                  {i18nT(CATEGORY_LABELS[option])}
                </option>
              ))}
            </select>
          </Field>
          <TemplateScreenshotsField
            projectId={projectId}
            appId={appId}
            name={trimmed || appName}
            disabled={busy !== null}
          />
          <fieldset className="flex flex-col gap-1.5" disabled={busy !== null}>
            <legend className="mb-1.5 text-label font-medium">
              {i18nT("Who can install it")}
            </legend>
            <label className="flex items-center gap-2 text-body">
              <input
                type="radio"
                name="app-template-visibility"
                value="organization"
                checked={visibility === "organization"}
                onChange={() => setVisibility("organization")}
              />
              {i18nT("Organization")}
            </label>
            <label
              className={`flex items-center gap-2 text-body ${isSystemAdmin ? "" : "text-muted-foreground"}`}
            >
              <input
                type="radio"
                name="app-template-visibility"
                value="everyone"
                checked={visibility === "everyone"}
                disabled={!isSystemAdmin}
                onChange={() => setVisibility("everyone")}
              />
              {i18nT("Everyone")}
            </label>
            {!isSystemAdmin ? (
              <span className="text-caption text-muted-foreground">
                {i18nT("Only a system administrator can publish to everyone.")}
              </span>
            ) : null}
          </fieldset>
          <ErrorNote>{error}</ErrorNote>
          <DialogFooter className="items-center">
            {publication ? (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                className="mr-auto text-destructive"
                onClick={() => void unpublish()}
                disabled={busy !== null}
              >
                {busy === "unpublishing" ? (
                  <IconLoader2 size={14} className="animate-spin" />
                ) : null}
                {i18nT("Unpublish template")}
              </Button>
            ) : null}
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={onClose}
              disabled={busy !== null}
            >
              {i18nT("Cancel")}
            </Button>
            <Button type="submit" size="sm" disabled={!canSubmit}>
              {busy === "publishing" ? (
                <IconLoader2 size={14} className="animate-spin" />
              ) : null}
              {publication ? i18nT("Publish update") : i18nT("Publish")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
