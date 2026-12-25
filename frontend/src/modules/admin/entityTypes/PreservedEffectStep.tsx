import { useI18n } from "@/lib/i18n";

/**
 * A step the action editor cannot edit field by field, such as creating or
 * updating related records or swapping two properties. It is shown as stored
 * and saved back unchanged, so editing the rest of the action never alters it.
 */
export function PreservedEffectStep({
  effect,
}: {
  effect: Record<string, unknown>;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="space-y-2 border-t border-border p-2 text-xs">
      <p className="text-muted-foreground">
        {i18nT(
          "This step was set up through the API or an agent. Saving keeps it exactly as it is; change it there.",
        )}
      </p>
      <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all rounded border border-border bg-muted/30 p-2 font-mono text-[11px]">
        {JSON.stringify(effect, null, 2)}
      </pre>
    </div>
  );
}
