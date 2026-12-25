import { IconBox, type TablerIcon } from "@tabler/icons-react";
import { createElement, lazy, Suspense, useMemo } from "react";
import { cn } from "@/lib/utils";
import {
  ENTITY_TYPE_ICON_OPTIONS,
  iconExportNameFromKey,
  resolveEntityTypeIcon,
} from "./entityTypeIconRegistry";

export function EntityTypeIcon({
  icon,
  className,
}: {
  icon: string | null | undefined;
  className?: string;
}) {
  const known = !icon || ENTITY_TYPE_ICON_OPTIONS.some((option) => option.key === icon);
  const classNames = cn("shrink-0 text-muted-foreground", className);
  const DynamicIcon = useMemo(
    () =>
      lazy(async () => {
        const module = await import("@tabler/icons-react");
        const catalog = module.icons as unknown as Record<string, TablerIcon>;
        const candidate = catalog[iconExportNameFromKey(icon ?? "")];
        return { default: candidate ?? IconBox };
      }),
    [icon],
  );

  if (!known) {
    return (
      <Suspense fallback={<IconBox aria-hidden className={classNames} />}>
        <DynamicIcon aria-hidden className={classNames} />
      </Suspense>
    );
  }

  return createElement(resolveEntityTypeIcon(icon), {
    "aria-hidden": true,
    className: classNames,
  });
}
