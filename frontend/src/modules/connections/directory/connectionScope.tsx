import { cn } from "@/lib/utils";
import type { ScopeSummary } from "./scopeSummary";

export function ScopeBadge({
  scope,
  size = "md",
}: {
  scope: ScopeSummary;
  size?: "md" | "lg";
}) {
  const { Icon } = scope;
  return (
    <span
      className={cn(
        "inline-flex max-w-full items-start gap-1.5 self-start rounded-md border text-left font-medium",
        size === "lg" ? "px-2.5 py-1.5 text-sm" : "px-2 py-1 text-xs",
        scope.className,
      )}
      title={scope.detail}
    >
      <Icon className={size === "lg" ? "mt-0.5 size-4 shrink-0" : "mt-px size-3.5 shrink-0"} />
      <span className="break-words">{scope.title}</span>
    </span>
  );
}
