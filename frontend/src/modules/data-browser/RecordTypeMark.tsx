import { EntityTypeIcon } from "@/modules/admin/entityTypes/EntityTypeIcon";
import { cn } from "@/lib/utils";
import type { EntityTypeFacet } from "@/modules/workspace/useWorkspaceEntityFacets";

/** A record type's icon in its own color, blue when it declares none. */
export function RecordTypeMark({
  type,
  icon,
  color,
  className,
}: {
  type?: EntityTypeFacet;
  icon?: string | null;
  color?: string | null;
  /** Sizes the icon; the default is `size-5`. */
  className?: string;
}) {
  const tint = type?.color ?? color;
  return (
    <span
      className="grid shrink-0 place-items-center text-blue-600 dark:text-blue-400"
      style={tint ? { color: tint } : undefined}
    >
      <EntityTypeIcon
        icon={type?.icon ?? icon}
        className={cn("size-5 text-current", className)}
      />
    </span>
  );
}
