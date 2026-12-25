import { Button } from "@/components/ui/button";
import { defineText, useI18n } from "@/lib/i18n";

export function SourceContractReadiness({
  missingTypes,
  savedReason,
  settingsSaved = false,
  busy,
  onConfigure,
}: {
  missingTypes: { name: string; label: string }[];
  savedReason?: string;
  settingsSaved?: boolean;
  busy: boolean;
  onConfigure?: (entityType: string) => void;
}) {
  const { t } = useI18n();
  if (!missingTypes.length && !savedReason && !settingsSaved) return null;
  return (
    <section className="space-y-2 text-xs" aria-label={t("Required setup")}>
      <p
        role="status"
        className="font-medium text-amber-700 dark:text-amber-400"
      >
        {settingsSaved
          ? t("Extraction settings saved. Setup is still incomplete.")
          : t("Matching setup is required before extraction can run.")}
      </p>
      {savedReason ? (
        <p className="text-muted-foreground">{savedReason}</p>
      ) : null}
      {missingTypes.length ? (
        <>
          <p className="text-muted-foreground">
            {t(
              defineText("Choose how each kind identifies an existing item or sends a possible match for review."),
            )}
          </p>
          <div className="max-h-48 overflow-y-auto border border-border">
            {missingTypes.map((type) => (
              <div
                key={type.name}
                className="flex min-w-0 items-center gap-3 border-b border-border px-3 py-2 last:border-b-0"
              >
                <span className="min-w-0 flex-1 break-all">{type.label}</span>
                {onConfigure ? (
                  <Button
                    size="sm"
                    variant="outline"
                    className="shrink-0"
                    disabled={busy}
                    aria-label={t("Save and configure matching for {name}", {
                      name: type.label,
                    })}
                    onClick={() => onConfigure(type.name)}
                  >
                    {t("Configure matching")}
                  </Button>
                ) : (
                  <span className="shrink-0 text-muted-foreground">
                    {t("Not configured")}
                  </span>
                )}
              </div>
            ))}
          </div>
          {onConfigure ? (
            <p className="text-muted-foreground">
              {t(
                "Your extraction settings are saved before opening matching setup.",
              )}
            </p>
          ) : null}
        </>
      ) : null}
    </section>
  );
}
