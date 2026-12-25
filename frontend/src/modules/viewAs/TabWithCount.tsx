import { Pill } from "@/components/ui/pill";
import { defineSourceText as i18nT } from "@/lib/i18n";

/** An attention count, as the warn pill Lodge uses for things waiting on someone. Nothing at zero. */
export function WaitingCount({ count }: { count: number }) {
  if (count <= 0) return null;
  return (
    <span data-testid="unapproved-count">
      <Pill tone="warn" className="relative">
        <span aria-hidden>{count}</span>
        <span className="sr-only">
          {count === 1
            ? i18nT("1 change waiting for approval")
            : i18nT("{count} changes waiting for approval", { count })}
        </span>
      </Pill>
    </span>
  );
}

/** A tab label with the count of changes waiting beside it, hidden at zero. */
export function TabWithCount({
  label,
  count,
}: {
  label: string;
  count: number;
}) {
  if (count <= 0) return <>{label}</>;
  return (
    <span className="inline-flex items-center gap-1.5">
      {label}
      <WaitingCount count={count} />
    </span>
  );
}
