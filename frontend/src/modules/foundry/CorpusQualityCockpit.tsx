import type { CorpusDetail, DuplicateCluster } from "./api";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

function compact(value: number): string {
  return new Intl.NumberFormat(getActiveLocale(), {
    notation: value >= 10_000 ? "compact" : "standard",
    maximumFractionDigits: value >= 10_000 ? 1 : 0,
  }).format(value);
}

function percent(value: number): string {
  return `${(value * 100).toFixed(1)}%`;
}

function metric(value: number | undefined): number {
  return Number.isFinite(value) ? Number(value) : 0;
}

function host(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

function Stat({
  label,
  value,
  detail,
}: {
  label: string;
  value: string;
  detail?: string;
}) {
  return (
    <div className="border-r border-border px-3 py-2 last:border-r-0">
      <div className="truncate text-caption font-medium text-muted-foreground">
        {label}
      </div>
      <div className="truncate font-mono text-sm font-semibold leading-5 text-foreground">
        {value}
      </div>
      {detail && <div className="text-xs text-muted-foreground">{detail}</div>}
    </div>
  );
}

function SectionTitle({ title }: { title: string }) {
  return (
    <div className="flex h-9 items-center border-b border-border px-3 text-xs font-semibold text-muted-foreground">
      {title}
    </div>
  );
}

function Empty({ text }: { text: string }) {
  return (
    <div className="px-3 py-8 text-center text-sm text-muted-foreground">
      {text}
    </div>
  );
}

function DenseTable({
  headers,
  rows,
}: {
  headers: string[];
  rows: string[][];
}) {
  if (!rows.length) return <Empty text={defineSourceText("No rows")} />;
  return (
    <div className="max-h-72 overflow-y-auto">
      <table className="w-full table-fixed text-xs">
        <thead className="sticky top-0 bg-muted text-muted-foreground">
          <tr>
            {headers.map((h) => (
              <th key={h} className="px-2 py-1.5 text-left font-medium">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={index} className="border-t border-border">
              {row.map((cell, cellIndex) => (
                <td key={cellIndex} className="truncate px-2 py-1.5">
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function CorpusQualityCockpit({ detail }: { detail: CorpusDetail }) {
  const { t: i18nT } = useI18n();
  const quality = detail.report.quality_summary;
  const canonical = detail.report.canonical_summary;
  return (
    <section className="border-b border-border">
      <SectionTitle title={i18nT("Crawl Quality")} />
      <div className="grid grid-cols-6 border-b border-border">
        <Stat
          label={defineSourceText("Content")}
          value={compact(metric(quality.content_fetches))}
          detail={percent(metric(quality.content_fetch_share))}
        />
        <Stat
          label={defineSourceText("Boilerplate")}
          value={compact(metric(quality.boilerplate_fetches))}
          detail={percent(metric(quality.boilerplate_fetch_share))}
        />
        <Stat
          label={defineSourceText("Exact Dupes")}
          value={compact(metric(canonical.exact_content_duplicate_fetches))}
          detail={percent(metric(quality.exact_duplicate_fetch_share))}
        />
        <Stat
          label={defineSourceText("Title Dupes")}
          value={compact(metric(canonical.title_duplicate_fetches))}
          detail={percent(metric(quality.title_duplicate_fetch_share))}
        />
        <Stat
          label={defineSourceText("Content Title")}
          value={compact(metric(quality.content_title_duplicate_fetches))}
          detail={percent(metric(quality.content_title_duplicate_share))}
        />
        <Stat
          label={defineSourceText("Noise Title")}
          value={compact(metric(quality.boilerplate_title_duplicate_fetches))}
          detail={percent(metric(quality.boilerplate_title_duplicate_share))}
        />
      </div>
      <div className="grid grid-cols-2">
        <DuplicateClusters
          title={i18nT("Content Title Clusters")}
          rows={(canonical.top_content_title_clusters ?? []).slice(0, 8)}
        />
        <DuplicateClusters
          title={i18nT("Boilerplate Title Clusters")}
          rows={(canonical.top_boilerplate_title_clusters ?? []).slice(0, 8)}
        />
      </div>
    </section>
  );
}

function DuplicateClusters({
  title,
  rows,
}: {
  title: string;
  rows: DuplicateCluster[];
}) {
  return (
    <div className="border-r border-border last:border-r-0">
      <SectionTitle title={title} />
      <DenseTable
        headers={["Title", "Class", "Fetches", "Hosts", "Sample"]}
        rows={rows.map((row) => [
          row.cluster_key,
          row.page_class ?? "-",
          compact(row.size),
          compact(row.host_count),
          row.sample_urls[0] ? host(row.sample_urls[0]) : "-",
        ])}
      />
    </div>
  );
}
