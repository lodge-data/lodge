import { Pill } from "@/components/ui/pill";
import { useI18n } from "@/lib/i18n";
import {
  parseOverlapExample,
  type ParsedOverlapExample,
} from "./branchOverlapFormat";

/**
 * Structured comparison list for branch/Main overlaps and scratch records.
 * Replaces raw snake_case text dumps with scannable "Added on this branch" vs
 * "Already on Main" rows.
 */
export function BranchOverlapItems({ examples }: { examples: string[] }) {
  const { t } = useI18n();
  if (!examples.length) return null;

  const parsed = examples.map(parseOverlapExample);
  const comparisons = parsed.filter(
    (item): item is Exclude<ParsedOverlapExample, { kind: "item" }> =>
      item.kind !== "item",
  );
  const plainItems = parsed.filter(
    (item): item is Extract<ParsedOverlapExample, { kind: "item" }> =>
      item.kind === "item",
  );

  return (
    <div className="space-y-2">
      {comparisons.length > 0 ? (
        <div className="overflow-hidden rounded-lg border border-border bg-background">
          <div className="grid grid-cols-1 gap-x-3 border-b bg-surface-raised px-3 py-1 text-caption font-medium text-muted-foreground @min-[540px]:grid-cols-[minmax(0,1fr)_minmax(0,1.25fr)]">
            <span>{t("Added on this branch")}</span>
            <span className="hidden @min-[540px]:inline">
              {t("Already on Main")}
            </span>
          </div>
          <ul className="max-h-56 divide-y divide-border/60 overflow-y-auto">
            {comparisons.map((item, index) => (
              <li
                key={`${index}:${item.rawName}`}
                className="grid grid-cols-1 items-center gap-x-3 gap-y-1 px-3 py-1.5 @min-[540px]:grid-cols-[minmax(0,1fr)_minmax(0,1.25fr)]"
              >
                <div className="min-w-0">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <Pill tone="neutral" className="shrink-0">
                      {item.kind === "relationship" ? t("Link") : t("Action")}
                    </Pill>
                    <span
                      className="truncate text-label font-medium text-foreground"
                      title={item.rawName}
                    >
                      {item.name}
                    </span>
                  </div>
                  <span className="mt-0.5 block truncate text-caption text-muted-foreground">
                    {item.kind === "relationship"
                      ? `${item.from} → ${item.to}`
                      : t("On {value0}", { value0: item.target })}
                  </span>
                </div>
                <div className="flex min-w-0 flex-wrap items-center gap-1">
                  <span className="mr-1 text-caption text-muted-foreground @min-[540px]:hidden">
                    {t("Main:")}
                  </span>
                  {item.existing.map((sibling) => (
                    <span
                      key={sibling.raw}
                      title={sibling.raw}
                      className="inline-flex max-w-full items-center gap-1 rounded-md border border-border/80 bg-surface-raised px-2 py-0.5 text-caption text-foreground"
                    >
                      <span className="truncate">{sibling.label}</span>
                      {sibling.crossProject ? (
                        <span className="shrink-0 text-muted-foreground">
                          · {t("shared")}
                        </span>
                      ) : null}
                    </span>
                  ))}
                </div>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {plainItems.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-border bg-background px-3 py-2">
          <span className="text-caption font-medium text-muted-foreground">
            {t("Manual records")}
          </span>
          {plainItems.map((item, index) => (
            <span
              key={`${index}:${item.label}`}
              className="rounded-md border border-border/80 bg-surface-raised px-2 py-0.5 text-caption text-foreground"
            >
              {item.label}
            </span>
          ))}
        </div>
      ) : null}
    </div>
  );
}
