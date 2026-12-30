import { defineText, useI18n } from "@/lib/i18n";

/** What each kind of awaited work is called. The server sends the kind. */
const WAITING_TEXT: Record<string, ReturnType<typeof defineText>> = {
  managed_pipeline_run: defineText(
    "A pipeline is running. This chat carries on when it finishes.",
  ),
  connector_import: defineText(
    "An import is running. This chat carries on when it finishes.",
  ),
  tabular_materialization: defineText(
    "Records are loading. This chat carries on when they are in.",
  ),
  entity_resolution_run: defineText(
    "Duplicate records are being matched. This chat carries on when that finishes.",
  ),
  input_request: defineText("Waiting for your answer. This chat carries on once you give it."),
  operation_run: defineText(
    "Waiting for a review. This chat carries on once it is decided.",
  ),
  lodge_update: defineText("Lodge was just updated. This chat carries on in a moment."),
};

const WAITING_FALLBACK = defineText(
  "Work is running in the background. This chat carries on when it finishes.",
);

export function WaitingChatLine({ waitingFor }: { waitingFor: string | null }) {
  const { t } = useI18n();
  if (waitingFor === null) return null;
  return (
    <p role="status" className="px-1 text-sm text-muted-foreground">
      {t(WAITING_TEXT[waitingFor] ?? WAITING_FALLBACK)}
    </p>
  );
}
