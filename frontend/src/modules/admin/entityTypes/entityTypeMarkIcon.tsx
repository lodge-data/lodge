import type { ComponentType } from "react";

import type { ShellIconProps } from "@/components/layout/ShellIcons";
import { cn } from "@/lib/utils";
import { EntityTypeIcon } from "./EntityTypeIcon";

const marks = new Map<string, ComponentType<ShellIconProps>>();

/**
 * An entity type's chosen icon in its chosen color, shaped like a kind mark so
 * it can stand in wherever an entity has no picture of its own. Cached per
 * icon and color so a mark keeps one component identity across renders.
 */
export function entityTypeMarkIcon(
  icon: string | null | undefined,
  color: string | null | undefined,
): ComponentType<ShellIconProps> {
  const key = `${icon ?? ""}|${color ?? ""}`;
  const cached = marks.get(key);
  if (cached) return cached;
  function EntityTypeMark({ className, size }: ShellIconProps) {
    return (
      <span
        aria-hidden
        className={cn(
          "inline-grid shrink-0 place-items-center",
          !color && "text-muted-foreground",
          className,
        )}
        style={{
          ...(color ? { color } : {}),
          ...(size === undefined ? {} : { width: size, height: size }),
        }}
      >
        <EntityTypeIcon icon={icon} className="size-full text-current" />
      </span>
    );
  }
  marks.set(key, EntityTypeMark);
  return EntityTypeMark;
}
