import type { ReactNode } from "react";

export function EmptyState({
  message,
  children,
}: {
  message: string;
  children?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center gap-3 rounded border border-dashed border-border px-4 py-8 text-center">
      <p className="max-w-sm text-xs text-muted-foreground">{message}</p>
      {children}
    </div>
  );
}

export function EditorGroup({
  title,
  hint,
  children,
}: {
  title: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <section className="rounded border border-border bg-background/70 p-2">
      <div className="mb-2 text-caption font-medium text-muted-foreground">
        {title}
      </div>
      {hint ? <p className="mb-2 text-xs text-muted-foreground">{hint}</p> : null}
      {children}
    </section>
  );
}
