import { IconBuilding, IconWorld } from "@tabler/icons-react";

import { useI18n } from "@/lib/i18n";

import type { AppTemplate } from "./api";

/** Who published the template and who can install it, in one line. */
export function TemplatePublisher({ template }: { template: AppTemplate }) {
  const { t: i18nT } = useI18n();
  const everyone = template.visibility === "everyone";
  const Icon = everyone ? IconWorld : IconBuilding;
  const reach = everyone
    ? i18nT("Available across Lodge")
    : i18nT("Your organization only");
  return (
    <span className="flex min-w-0 items-center gap-1 text-caption text-muted-foreground">
      <Icon size={12} aria-hidden className="shrink-0" />
      <span className="break-words [overflow-wrap:anywhere]">
        {template.organization_name
          ? i18nT("{value0} · {value1}", {
              value0: template.organization_name,
              value1: reach,
            })
          : reach}
      </span>
    </span>
  );
}
