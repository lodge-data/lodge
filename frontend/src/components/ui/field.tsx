import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/** Classes for a compact text input or select that sizes itself. */
export const inputClass =
  "h-8 min-w-0 rounded-lg border border-input bg-background px-2.5 text-meta outline-none transition-[border-color,box-shadow] duration-150 placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/40 disabled:cursor-not-allowed disabled:opacity-50";

/** Classes for text inputs and selects that fill a `Field`. */
export const fieldClass = `w-full ${inputClass}`;

/** A labelled form control with optional help text under it. */
export function Field({
  label,
  help,
  children,
  className,
}: {
  label: ReactNode;
  help?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <label className={cn("flex min-w-0 flex-col gap-1.5", className)}>
      <span className="text-label font-medium text-foreground">{label}</span>
      {children}
      {help && (
        <span className="text-caption text-muted-foreground">{help}</span>
      )}
    </label>
  );
}
