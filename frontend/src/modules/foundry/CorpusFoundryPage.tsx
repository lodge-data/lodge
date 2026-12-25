import {
  IconDatabase,
  IconExternalLink,
  IconRefresh,
  IconWorldSearch,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import {
  fetchCorpora,
  fetchCorpusDetail,
  type ClassificationRow,
  type CorpusDetail,
  type CorpusSummary,
  type FetchRow,
  type MaterializedDocumentRow,
  type MaterializedTableRow,
} from "./api";
import { CorpusQualityCockpit } from "./CorpusQualityCockpit";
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

function when(value: string | null): string {
  if (!value) return "-";
  return new Date(value).toLocaleString(getActiveLocale());
}

function shortId(value: string): string {
  return value.slice(0, 8);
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
      <div className="truncate text-caption font-medium uppercase tracking-wide text-muted-foreground">
        {label}
      </div>
      <div className="truncate font-mono text-sm font-semibold leading-5 text-foreground">
        {value}
      </div>
      {detail && <div className="text-xs text-muted-foreground">{detail}</div>}
    </div>
  );
}

function Pill({ children }: { children: string }) {
  return (
    <span className="inline-flex max-w-[12rem] items-center truncate rounded border border-border px-1.5 py-0.5 text-caption text-muted-foreground">
      {children}
    </span>
  );
}

function Empty({ text }: { text: string }) {
  return (
    <div className="px-3 py-8 text-center text-sm text-muted-foreground">
      {text}
    </div>
  );
}

function CorpusRail({
  corpora,
  selectedId,
  onSelect,
}: {
  corpora: CorpusSummary[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <aside className="w-80 shrink-0 border-r border-border bg-muted/20">
      <div className="flex h-12 items-center gap-2 border-b border-border px-3">
        <IconWorldSearch className="h-4 w-4 text-muted-foreground" />
        <div className="min-w-0">
          <div className="text-sm font-semibold">{i18nT("Corpus Foundry")}</div>
          <div className="text-caption text-muted-foreground">
            {i18nT("Private Lodge operator plane")}
          </div>
        </div>
      </div>
      <div className="h-[calc(100vh-3rem)] overflow-y-auto">
        {corpora.map((corpus) => (
          <button
            key={corpus.id}
            type="button"
            onClick={() => onSelect(corpus.id)}
            className={`block w-full border-b border-border px-3 py-3 text-left hover:bg-surface-hover ${
              selectedId === corpus.id ? "bg-background" : ""
            }`}
          >
            <div className="truncate text-sm font-medium">{corpus.name}</div>
            <div className="mt-1 flex items-center gap-2 text-caption text-muted-foreground">
              <span>{corpus.project_name}</span>
              <span>
                {i18nRich("{value0} fetches", {
                  value0: compact(corpus.successful_fetches),
                })}
              </span>
            </div>
            <div className="mt-2 grid grid-cols-3 gap-2 text-caption tabular-nums">
              <span>
                {i18nRich("{value0} urls", {
                  value0: compact(corpus.frontier_urls),
                })}
              </span>
              <span>
                {i18nRich("{value0} cls", {
                  value0: compact(corpus.classifications),
                })}
              </span>
              <span>
                {i18nRich("{value0} usable", {
                  value0: compact(
                    corpus.materialized_documents + corpus.available_datatables,
                  ),
                })}
              </span>
            </div>
            {corpus.missing_datatable_storage > 0 && (
              <div className="mt-1 text-caption text-destructive">
                {i18nRich("{value0} stale table blobs", {
                  value0: compact(corpus.missing_datatable_storage),
                })}
              </div>
            )}
          </button>
        ))}
      </div>
    </aside>
  );
}

function DetailHeader({
  detail,
  loading,
  onRefresh,
}: {
  detail: CorpusDetail;
  loading: boolean;
  onRefresh: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const s = detail.summary;
  return (
    <div className="border-b border-border">
      <div className="flex h-12 items-center justify-between px-4">
        <div className="min-w-0">
          <div className="truncate text-sm font-semibold">{s.name}</div>
          <div className="truncate text-caption text-muted-foreground">
            {i18nT("{value0} · corpus {value1} · updated {value2} {value3}", {
              value0: s.project_name,
              value1: shortId(s.id),
              value2: " ",
              value3: when(s.updated_at),
            })}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Button size="sm" variant="outline" asChild>
            <Link to={`/projects/${s.project_id}/workspace`}>
              <IconExternalLink className="mr-1 h-3.5 w-3.5" />
              {i18nRich("Open project")}
            </Link>
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={onRefresh}
            disabled={loading}
          >
            <IconRefresh
              className={`mr-1 h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
            />
            {i18nT("Refresh")}
          </Button>
        </div>
      </div>
      <div className="grid grid-cols-6 border-t border-border bg-background">
        <Stat
          label={defineSourceText("Successful")}
          value={compact(s.successful_fetches)}
          detail={defineSourceText("{value0} hosts", { value0: s.fetched_host_count })}
        />
        <Stat
          label={defineSourceText("Frontier")}
          value={compact(s.frontier_urls)}
          detail={defineSourceText("{value0} queued", { value0: compact(s.queued_urls) })}
        />
        <Stat
          label={defineSourceText("Classified")}
          value={compact(s.classifications)}
          detail={Object.entries(detail.report.classification_action_counts)
            .map(([k, v]) => `${k}: ${v}`)
            .join(" · ")}
        />
        <Stat label={defineSourceText("Documents")} value={compact(s.materialized_documents)} />
        <Stat
          label={defineSourceText("Tables")}
          value={compact(s.available_datatables)}
          detail={
            s.missing_datatable_storage > 0
              ? defineSourceText("{value0} stale", { value0: compact(s.missing_datatable_storage) })
              : defineSourceText("{value0} total", { value0: compact(s.materialized_datatables) })
          }
        />
        <Stat
          label={defineSourceText("Top Host")}
          value={percent(s.top_host_successful_fetch_share)}
          detail={defineSourceText("fetch share")}
        />
      </div>
    </div>
  );
}

function Profiles({ detail }: { detail: CorpusDetail }) {
  const { t: i18nT } = useI18n();
  return (
    <section className="border-b border-border">
      <div className="grid grid-cols-[1fr_22rem] gap-4 px-4 py-3">
        <div>
          <div className="mb-2 text-xs font-semibold uppercase text-muted-foreground">
            {i18nT("Active Profiles")}
          </div>
          <div className="flex flex-wrap gap-1.5">
            {detail.profiles.flatMap((profile) =>
              profile.focus_terms
                .slice(0, 24)
                .map((term) => (
                  <Pill key={`${profile.id}-${term}`}>{term}</Pill>
                )),
            )}
          </div>
        </div>
        <div className="text-xs text-muted-foreground">
          {detail.profiles.map((profile) => (
            <div
              key={profile.id}
              className="mb-2 rounded border border-border bg-muted/20 px-2 py-1.5"
            >
              <div className="font-medium text-foreground">{profile.name}</div>
              <div>
                {profile.vertical} · {profile.classifier_version}
              </div>
              <div className="truncate">
                {i18nT("hash {value0}", { value0: profile.profile_hash })}
              </div>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

function HostTables({ detail }: { detail: CorpusDetail }) {
  const { t: i18nT } = useI18n();
  return (
    <section className="grid grid-cols-2 border-b border-border">
      <div className="border-r border-border">
        <SectionTitle title={i18nT("Top Fetched Hosts")} />
        <DenseTable
          headers={["Host", "Fetches"]}
          rows={detail.report.top_fetched_hosts.map((row) => [
            row.host,
            compact(row.successful_fetches),
          ])}
        />
      </div>
      <div>
        <SectionTitle title={i18nT("Queued Frontier Hosts")} />
        <DenseTable
          headers={["Host", "Queued", "Avg score"]}
          rows={detail.top_queued_hosts.map((row) => [
            row.host,
            compact(row.count),
            row.average_score?.toFixed(3) ?? "-",
          ])}
        />
      </div>
    </section>
  );
}

function SectionTitle({ title }: { title: string }) {
  return (
    <div className="flex h-9 items-center border-b border-border px-3 text-xs font-semibold uppercase text-muted-foreground">
      {title}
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

function RecentFetches({ rows }: { rows: FetchRow[] }) {
  const { t: i18nT } = useI18n();
  return (
    <section className="border-b border-border">
      <SectionTitle title={i18nT("Recent Fetches")} />
      <DenseTable
        headers={["Status", "Code", "Title", "Host", "Quality", "Links"]}
        rows={rows.map((row) => [
          row.status,
          row.status_code?.toString() ?? "-",
          row.title || row.final_url || row.requested_url,
          host(row.final_url || row.requested_url),
          row.quality_score?.toFixed(3) ?? "-",
          compact(row.discovered_link_count),
        ])}
      />
    </section>
  );
}

function RecentClassifications({ rows }: { rows: ClassificationRow[] }) {
  const { t: i18nT } = useI18n();
  return (
    <section className="border-b border-border">
      <SectionTitle title={i18nT("Recent Classifications")} />
      <DenseTable
        headers={["Action", "Confidence", "Labels", "Title", "Reason"]}
        rows={rows.map((row) => [
          row.action,
          row.confidence.toFixed(3),
          row.labels.join(", "),
          row.title || row.url,
          row.reasons.join(", "),
        ])}
      />
    </section>
  );
}

function LinkedDocuments({ rows }: { rows: MaterializedDocumentRow[] }) {
  const { t: i18nT } = useI18n();
  return (
    <section className="border-r border-border">
      <SectionTitle title={i18nT("Lodge Documents")} />
      <div className="max-h-80 overflow-y-auto">
        {rows.map((row) => (
          <AssetLink
            key={row.mapping_id}
            href={
              row.document_id
                ? `/projects/${row.project_id}/documents/${row.document_id}`
                : null
            }
            title={row.title || row.source_url}
            meta={`${row.status} · quality ${row.quality_score?.toFixed(3) ?? "-"}`}
          />
        ))}
        {!rows.length && <Empty text={defineSourceText("No documents materialized")} />}
      </div>
    </section>
  );
}

function LinkedTables({ rows }: { rows: MaterializedTableRow[] }) {
  const { t: i18nT } = useI18n();
  return (
    <section>
      <SectionTitle title={i18nT("Lodge Data Tables")} />
      <div className="max-h-80 overflow-y-auto">
        {rows.map((row) => (
          <AssetLink
            key={row.mapping_id}
            href={
              row.datatable_id && row.storage_status === "available"
                ? `/projects/${row.project_id}/tables/${row.datatable_id}`
                : null
            }
            title={row.display_name || row.source_url}
            meta={`${row.storage_status} · ${row.status} · ${compact(row.row_count)} rows · ${row.column_count} cols`}
          />
        ))}
        {!rows.length && <Empty text={defineSourceText("No tables materialized")} />}
      </div>
    </section>
  );
}

function AssetLink({
  href,
  title,
  meta,
}: {
  href: string | null;
  title: string;
  meta: string;
}) {
  const body = (
    <div className="flex min-w-0 items-center justify-between gap-2 border-b border-border px-3 py-2 hover:bg-surface-hover">
      <div className="min-w-0">
        <div className="truncate text-xs font-medium">{title}</div>
        <div className="truncate text-caption text-muted-foreground">{meta}</div>
      </div>
      {href && (
        <IconExternalLink className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
      )}
    </div>
  );
  return href ? <Link to={href}>{body}</Link> : body;
}

export function CorpusFoundryPage() {
  const { t: i18nT } = useI18n();
  const [corpora, setCorpora] = useState<CorpusSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<CorpusDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadList = useCallback(async () => {
    const items = await fetchCorpora();
    setCorpora(items);
    setSelectedId((current) => current ?? items[0]?.id ?? null);
  }, []);

  const loadDetail = useCallback(async (id: string) => {
    setLoading(true);
    setError(null);
    try {
      setDetail(await fetchCorpusDetail(id));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadList().catch((err) =>
      setError(err instanceof Error ? err.message : String(err)),
    );
  }, [loadList]);

  useEffect(() => {
    if (selectedId) void loadDetail(selectedId);
  }, [loadDetail, selectedId]);

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-background text-foreground">
      <CorpusRail
        corpora={corpora}
        selectedId={selectedId}
        onSelect={setSelectedId}
      />
      <main className="min-w-0 flex-1 overflow-y-auto">
        {error && (
          <div className="m-4 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
            {error}
          </div>
        )}
        {!detail && !error && (
          <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
            <IconDatabase className="mr-2 h-4 w-4" />
            {selectedId ? i18nT("Loading corpus") : i18nT("No corpus found")}
          </div>
        )}
        {detail && (
          <>
            <DetailHeader
              detail={detail}
              loading={loading}
              onRefresh={() => selectedId && void loadDetail(selectedId)}
            />
            <Profiles detail={detail} />
            <CorpusQualityCockpit detail={detail} />
            <HostTables detail={detail} />
            <RecentFetches rows={detail.recent_fetches} />
            <RecentClassifications rows={detail.recent_classifications} />
            <section className="grid grid-cols-2">
              <LinkedDocuments rows={detail.materialized_documents} />
              <LinkedTables rows={detail.materialized_datatables} />
            </section>
            <Separator />
          </>
        )}
      </main>
    </div>
  );
}
