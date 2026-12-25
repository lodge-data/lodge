import type { ReactNode } from "react";

import { PILL_TONES, type PillTone } from "@/components/ui/pill-tones";
import { cn } from "@/lib/utils";
import { initials, splitPersona } from "./personaCheckText";

/** How many items a list shows before "+N more". */

/** A persona's initials in a round disc, the way people show elsewhere. */
export function PersonaInitials({
  label,
  className,
}: {
  label: string;
  className?: string;
}) {
  return (
    <span
      aria-hidden
      className={cn(
        "grid size-7 shrink-0 place-items-center rounded-full text-caption font-medium",
        PILL_TONES.accent,
        className,
      )}
    >
      {initials(splitPersona(label).name)}
    </span>
  );
}

/** A persona as a chip: initials, name, and role in muted text. */
export function PersonaChip({ label }: { label: string }) {
  const { name, role } = splitPersona(label);
  return (
    <span className="inline-flex h-6 max-w-full items-center gap-1.5 rounded-full border bg-background pl-0.5 pr-2 text-label">
      <PersonaInitials label={label} className="size-5 text-[10px]" />
      <span className="truncate font-medium" title={label}>
        {name}
      </span>
      {role ? (
        <span className="shrink-0 text-muted-foreground">{role}</span>
      ) : null}
    </span>
  );
}

/** An icon in a round disc tinted with a pill tone. */
export function ToneDisc({
  tone,
  children,
  className,
}: {
  tone: PillTone;
  children: ReactNode;
  className?: string;
}) {
  return (
    <span
      aria-hidden
      className={cn(
        "grid size-8 shrink-0 place-items-center rounded-full",
        PILL_TONES[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

