import { IconX } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";

export function LocatorSelectionBanner({
  onDismiss,
}: {
  onDismiss: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div
      className="absolute right-3 top-10 z-20 flex max-w-[min(22rem,calc(100%-1.5rem))] items-center gap-2 rounded-md border selection-glass bg-background/95 px-2.5 py-1.5 text-xs backdrop-blur-sm"
      data-testid="ontology-location-banner"
    >
      <span className="min-w-0 truncate font-medium text-primary">
        {i18nT("Cited node")}
      </span>
      <Button
        type="button"
        size="icon"
        variant="ghost"
        className="h-5 w-5"
        onClick={onDismiss}
        data-testid="ontology-location-dismiss"
        aria-label={i18nT("Dismiss cited location")}
      >
        <IconX className="h-3 w-3" />
      </Button>
    </div>
  );
}
