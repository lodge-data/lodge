import { Button } from "@/components/ui/button";
import { ErrorNote } from "@/components/ui/section";
import { useI18n } from "@/lib/i18n";

/** A failed load in the install dialog, with a retry for that load only. */
export function LoadFailure({
  message,
  onRetry,
}: {
  message: string;
  onRetry: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex flex-col items-start gap-2">
      <ErrorNote>{message}</ErrorNote>
      <Button size="sm" variant="outline" onClick={onRetry}>
        {i18nT("Try again")}
      </Button>
    </div>
  );
}
