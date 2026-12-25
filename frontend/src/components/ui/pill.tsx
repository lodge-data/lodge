import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { PILL_TONES, type PillTone } from "./pill-tones";

/** Short status text in a tinted pill. Text carries the meaning, no dot. */
export function Pill({
  children,
  tone = "neutral",
  className,
}: {
  children: ReactNode;
  tone?: PillTone;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex h-5 shrink-0 items-center whitespace-nowrap rounded-full px-2 text-caption font-medium",
        PILL_TONES[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}
