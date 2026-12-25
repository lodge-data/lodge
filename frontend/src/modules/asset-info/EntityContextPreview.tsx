import { IconLoader2 } from "@tabler/icons-react";
import { useI18n } from "@/lib/i18n";

export interface EntityDetailPreview {
  canonical_name: string;
  entity_type: string;
  mention_count: number;
  aliases?: string[];
  context_summary?: string;
  properties?: Record<string, unknown>;
  relationships?: unknown[];
  sources?: unknown[];
  profile?: { summary?: string } | null;
}

export function EntityContextPreview({
  detail,
  loading,
}: {
  detail: EntityDetailPreview | null;
  loading: boolean;
}) {
  const { t: i18nT } = useI18n();
  if (loading) {
    return (
      <div className="flex h-24 items-center justify-center border border-border">
        <IconLoader2
          className="size-4 animate-spin"
          aria-label={i18nT("Loading details")}
        />
      </div>
    );
  }
  if (!detail) {
    return (
      <div className="flex h-24 items-center justify-center border border-dashed border-border px-3 text-center text-xs text-muted-foreground">
        {i18nT("Select the info button on a result to inspect its evidence.")}
      </div>
    );
  }
  const summary = detail.profile?.summary || detail.context_summary;
  const properties = Object.entries(detail.properties ?? {}).filter(
    ([key, value]) => !key.startsWith("__") && value != null,
  );
  return (
    <section className="max-h-44 overflow-y-auto border border-border p-2">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="truncate text-sm font-medium">
            {detail.canonical_name}
          </p>
          <p className="text-xs text-muted-foreground">
            {i18nT(
              "{value0} · {value1} mentions · {value2} {value3} sources · {value4} {value5} relationships",
              {
                value0: detail.entity_type,
                value1: detail.mention_count,
                value2: " ",
                value3: detail.sources?.length ?? 0,
                value4: " ",
                value5: detail.relationships?.length ?? 0,
              },
            )}
          </p>
        </div>
      </div>
      {summary && <p className="mt-2 text-xs leading-5">{summary}</p>}
      {(detail.aliases?.length ?? 0) > 0 && (
        <p className="mt-2 text-xs">
          <span className="text-muted-foreground">{i18nT("Aliases:")}</span>
          {detail.aliases?.join(", ")}
        </p>
      )}
      {properties.length > 0 && (
        <dl className="mt-2 grid grid-cols-[auto_minmax(0,1fr)] gap-x-2 gap-y-1 text-xs">
          {properties.slice(0, 12).map(([key, value]) => (
            <div key={key} className="contents">
              <dt className="text-muted-foreground">
                {key.replaceAll("_", " ")}
              </dt>
              <dd className="min-w-0 break-words">
                {formatPropertyValue(value)}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </section>
  );
}

function formatPropertyValue(value: unknown): string {
  if (Array.isArray(value)) return value.map(String).join(", ");
  if (typeof value === "object") return "Structured value";
  return String(value);
}
