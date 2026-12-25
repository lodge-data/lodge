import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";

export function ConnectionRequiredPrompt({
  reason,
  onConnect,
  onCancel,
}: {
  reason?: string | null;
  onConnect: () => void;
  onCancel: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div
      role="alert"
      className="pointer-events-auto fixed bottom-6 right-6 z-[100] flex max-w-[calc(100vw-3rem)] flex-wrap items-center gap-2 rounded-md border bg-popover p-3 text-sm text-popover-foreground shadow-md"
    >
      <p>{reason || i18nT("This action needs a connected account.")}</p>
      <Button size="sm" onClick={onConnect}>
        {reason ? i18nT("Sign in again") : i18nT("Connect account")}
      </Button>
      <Button size="sm" variant="ghost" onClick={onCancel}>
        {i18nT("Cancel")}
      </Button>
    </div>
  );
}
