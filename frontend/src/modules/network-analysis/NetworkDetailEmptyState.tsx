import { IconPointer } from "@tabler/icons-react";
import { useI18n } from "@/lib/i18n";

export function NetworkDetailEmptyState() {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex h-full flex-col items-center justify-center gap-2 bg-card px-4 text-center text-xs text-muted-foreground">
      <IconPointer className="h-5 w-5 opacity-70" />
      <div className="font-medium text-foreground">
        {i18nT("Select a node")}
      </div>
      <div className="max-w-48">
        {i18nT(
          "Node details, properties, metrics, and relationships appear here.",
        )}
      </div>
    </div>
  );
}
