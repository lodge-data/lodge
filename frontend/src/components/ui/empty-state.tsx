import type { ComponentType, ReactNode } from "react";
import { cn } from "@/lib/utils";
import { useDensity, type Density } from "./density-context";

const PAGE = {
  comfortable: {
    box: "min-h-72 gap-2 p-8",
    disc: "size-16",
    glyph: 30,
    title: "mt-2 text-heading",
    body: "max-w-80 text-body",
  },
  compact: {
    box: "h-full min-h-40 gap-1.5 p-6",
    disc: "size-10",
    glyph: 20,
    title: "mt-1 text-body",
    body: "max-w-sm text-label",
  },
} as const;

/**
 * What a surface shows when it has nothing to list. `page` fills a list
 * area (icon disc, title, body), smaller at compact density for workspace
 * panes. `inline` sits inside a section as a dashed box.
 */
export function EmptyState({
  title,
  description,
  action,
  icon: Icon,
  variant = "inline",
  density,
}: {
  title: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
  icon?: ComponentType<{ size?: number; className?: string }>;
  variant?: "page" | "inline";
  density?: Density;
}) {
  const resolved = useDensity(density);
  const page = variant === "page" ? PAGE[resolved] : null;
  return (
    <div
      className={cn(
        "flex flex-col items-center text-center",
        page
          ? cn("justify-center", page.box)
          : "gap-1.5 rounded-xl border border-dashed px-6 py-10",
      )}
    >
      {Icon && (
        <span
          className={cn(
            "grid place-items-center rounded-full bg-muted text-muted-foreground",
            page ? page.disc : "mb-1 size-10",
          )}
        >
          <Icon size={page ? page.glyph : 20} />
        </span>
      )}
      <p className={cn("font-medium", page ? page.title : "text-body")}>
        {title}
      </p>
      {description && (
        <p
          className={cn(
            "text-muted-foreground",
            page ? page.body : "max-w-sm text-label",
          )}
        >
          {description}
        </p>
      )}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}
