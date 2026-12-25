import * as React from "react";
import { IconChevronRight } from "@tabler/icons-react";

import { cn } from "@/lib/utils";

export function Disclosure({
  summary,
  children,
  defaultOpen = false,
  mountOnOpen = false,
  className,
}: {
  summary: React.ReactNode;
  children: React.ReactNode;
  defaultOpen?: boolean;
  mountOnOpen?: boolean;
  className?: string;
}) {
  const [isOpen, setIsOpen] = React.useState(defaultOpen);
  const [hasOpened, setHasOpened] = React.useState(defaultOpen);
  const shouldRenderChildren = !mountOnOpen || hasOpened;

  return (
    <details
      open={isOpen}
      onToggle={(event) => {
        const nextOpen = event.currentTarget.open;
        setIsOpen(nextOpen);
        if (nextOpen) {
          setHasOpened(true);
        }
      }}
      className={cn(
        "group rounded-lg border border-border/60 bg-surface-sunken [&_summary::-webkit-details-marker]:hidden",
        className,
      )}
    >
      <summary className="flex cursor-pointer select-none items-center gap-2 px-2.5 py-1.5 text-label text-muted-foreground hover:text-foreground">
        <IconChevronRight className="h-3.5 w-3.5 transition-transform group-open:rotate-90" />
        {summary}
      </summary>
      <div className="border-t border-border/60 px-2.5 py-2 text-[12px]">
        {shouldRenderChildren ? children : null}
      </div>
    </details>
  );
}

export function JsonBlock({ value }: { value: unknown }) {
  return (
    <pre className="m-0 max-h-[280px] overflow-auto rounded-md bg-background p-2 font-mono text-caption leading-snug">
      {JSON.stringify(value ?? null, null, 2)}
    </pre>
  );
}
