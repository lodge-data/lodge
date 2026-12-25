import { useState } from "react";
import { extractErrorMessage } from "@/api/response";
import { useI18n } from "@/lib/i18n";
import {
  updatePublicAppBadge,
  type PublicAppPublicationState,
} from "./appPublication";

/**
 * Whether the published app shows the "Built with Lodge" badge and the line
 * under its sign-in card. Saved at once; the app does not need republishing.
 */
export function PublishedAppBadgeSetting({
  workspaceId,
  shown,
  onSaved,
}: {
  workspaceId: string;
  shown: boolean;
  onSaved: (state: PublicAppPublicationState) => void;
}) {
  const { t: i18nT } = useI18n();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = async (next: boolean) => {
    setSaving(true);
    setError(null);
    try {
      onSaved(await updatePublicAppBadge(workspaceId, next));
    } catch (failure) {
      setError(
        extractErrorMessage(failure, i18nT("The badge setting could not be saved.")),
      );
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="rounded-xl border border-border/60 bg-background">
      <label className="flex cursor-pointer items-center justify-between gap-4 px-3.5 py-3 has-[:disabled]:cursor-not-allowed has-[:disabled]:opacity-60">
        <span className="min-w-0 space-y-0.5">
          <span className="block text-label font-medium text-foreground">
            {i18nT("Show Built with Lodge")}
          </span>
          <span className="block text-xs text-muted-foreground">
            {shown
              ? i18nT(
                  "Viewers see a small Lodge badge and a link to build their own app.",
                )
              : i18nT("Viewers see no Lodge badge or link.")}
          </span>
        </span>
        <input
          type="checkbox"
          className="h-4 w-4 shrink-0 cursor-pointer accent-primary"
          checked={shown}
          disabled={saving}
          onChange={(event) => void save(event.target.checked)}
        />
      </label>
      {error ? (
        <p role="alert" className="border-t border-border/60 px-3.5 py-2 text-xs text-destructive">
          {error}
        </p>
      ) : null}
    </div>
  );
}
