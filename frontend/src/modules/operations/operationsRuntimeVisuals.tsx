import { IconActivityHeartbeat, IconWorld } from "@tabler/icons-react";

import { cn } from "@/lib/utils";
import { EntityTypeIcon } from "@/modules/admin/entityTypes/EntityTypeIcon";
import { useI18n } from "@/lib/i18n";

export function RuntimeTypeIcon({
  icon,
  className,
}: {
  icon: string | null;
  className?: string;
}) {
  return (
    <EntityTypeIcon
      icon={icon}
      className={cn("text-muted-foreground", className)}
    />
  );
}

export function LayerMark({ stratum }: { stratum: string }) {
  const { t: i18nT } = useI18n();
  const operational = stratum === "operational";
  const Icon = operational ? IconActivityHeartbeat : IconWorld;
  return (
    <span
      className={cn(
        "inline-flex max-w-full items-center gap-1.5 whitespace-nowrap",
        operational
          ? "text-violet-700 dark:text-violet-300"
          : "text-sky-700 dark:text-sky-300",
      )}
    >
      <Icon aria-hidden="true" className="h-3.5 w-3.5" />
      {operational ? i18nT("Operational") : i18nT("World")}
    </span>
  );
}
