/**
 * Public embed page — no auth required.
 *
 * Redeems a capability token issued by an admin and renders a
 * read-only, iframe-embeddable view of the underlying publication.
 * The token IS the access credential; no cookies or session state
 * are involved so the page renders cleanly inside a cross-origin
 * iframe.
 *
 * Renders the publication's actual content via a per-source-type
 * dispatch — network, document, spreadsheet, and transform
 * publications each render their frozen content directly.
 * The citation block is condensed to a footer instead of being
 * THE page, so an iframe at the default 400px height shows
 * meaningful content rather than a citation card.
 *
 * Route: /embed/:token (outside RequireAuth in App.tsx)
 */

import { useEffect, lazy, useState, Suspense, type ReactElement } from "react";
import ReactMarkdown from "react-markdown";
import { useParams } from "react-router-dom";
import remarkGfm from "remark-gfm";
import { BASE_URL } from "@/api/client";
import type {
  NetworkEntitiesPayload,
  NetworkMappingPayload,
} from "./EmbedNetworkBody";
import {
  EmbedTransformBody,
  type TransformPayload,
} from "./EmbedTransformBody";
import type { EmbedSourceType } from "./embedSourceTypes";
import { defineSourceText, useI18n } from "@/lib/i18n";

const LazyEmbedNetworkBody = lazy(() =>
  import("./EmbedNetworkBody").then((module) => ({
    default: module.EmbedNetworkBody,
  })),
);

export interface EmbedPayload {
  asset_kind: string;
  content_mode: "snapshot" | "interactive_network";
  label: string;
  description: string | null;
  source_name_at_publish: string | null;
  source_type: string | null;
  citation_metadata: CitationMetadata | null;
  payload: PublicationPayload | null;
  expires_at: string | null;
  promotion?: { label: string; url: string } | null;
}

interface CitationMetadata {
  title?: string;
  description?: string;
  creators?: Array<{ name: string; orcid?: string }>;
  publisher?: string;
  publication_year?: number;
  resource_type?: string;
  doi?: string;
  license?: string;
  subjects?: string[];
}

// Discriminated union over the publish-adapter shapes. ``source_kind``
// distinguishes the two network variants (entities vs mapping); the
// outer ``source_type`` distinguishes between top-level publication
// kinds. Everything is optional because we receive whatever the
// adapter wrote — the renderer falls back gracefully when expected
// fields are missing.
interface DocumentWorkspacePayload {
  source_type?: "document_workspace";
  name?: string;
  content_format?: string;
  materialized_text?: string;
}

interface SpreadsheetPayload {
  source_type?: "spreadsheet";
  name?: string | null;
  description?: string | null;
  data_source_kind?: string | null;
  state_json?: Record<string, unknown> | null;
}

type PublicationPayload =
  | NetworkEntitiesPayload
  | NetworkMappingPayload
  | DocumentWorkspacePayload
  | SpreadsheetPayload
  | TransformPayload
  | Record<string, unknown>;

type EmbedRenderer = (props: {
  body: PublicationPayload;
  payload: EmbedPayload;
  embedToken?: string | null;
}) => ReactElement;

const EMBED_RENDERERS = {
  network: ({ body, payload, embedToken }) => (
    <Suspense fallback={<EmbedLoadingState label={defineSourceText("Loading network…")} />}>
      <LazyEmbedNetworkBody
        body={body as NetworkEntitiesPayload | NetworkMappingPayload}
        contentMode={payload.content_mode}
        embedToken={embedToken}
        promotion={payload.promotion}
      />
    </Suspense>
  ),
  document_workspace: ({ body }) => (
    <DocumentWorkspaceBody body={body as DocumentWorkspacePayload} />
  ),
  spreadsheet: ({ body }) => (
    <SpreadsheetBody body={body as SpreadsheetPayload} />
  ),
  transform: ({ body }) => (
    <EmbedTransformBody body={body as TransformPayload} />
  ),
} satisfies Record<EmbedSourceType, EmbedRenderer>;

function hasEmbedRenderer(
  sourceType: string | null,
): sourceType is EmbedSourceType {
  return (
    sourceType !== null &&
    Object.prototype.hasOwnProperty.call(EMBED_RENDERERS, sourceType)
  );
}

async function redeemToken(
  token: string,
  signal: AbortSignal,
): Promise<EmbedPayload> {
  const res = await fetch(`${BASE_URL}/embeds/${encodeURIComponent(token)}`, {
    signal,
  });
  if (!res.ok) {
    throw new Error(defineSourceText("embed not found"));
  }
  return res.json() as Promise<EmbedPayload>;
}

export function EmbedPage() {
  const { t: i18nT } = useI18n();
  const { token } = useParams<{ token: string }>();
  const [payload, setPayload] = useState<EmbedPayload | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    if (!token) {
      queueMicrotask(() => setError(true));
      return;
    }
    const controller = new AbortController();
    redeemToken(token, controller.signal)
      .then(setPayload)
      .catch((e: unknown) => {
        if (e instanceof Error && e.name === "AbortError") return;
        setError(true);
      });
    return () => controller.abort();
  }, [token]);

  if (error) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background p-6">
        <div className="max-w-md text-center">
          <div className="mb-3 text-4xl text-muted-foreground">404</div>
          <div className="text-sm text-muted-foreground">
            {i18nT("This embed is unavailable or has expired.")}
          </div>
        </div>
      </div>
    );
  }

  if (!payload) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background">
        <div className="h-6 w-6 animate-spin rounded-full border-2 border-muted border-t-foreground" />
      </div>
    );
  }

  const meta = payload.citation_metadata;
  const title = meta?.title ?? payload.label;

  return (
    <div className="flex h-screen flex-col bg-background">
      <header className="flex shrink-0 items-baseline justify-between gap-3 border-b border-border px-4 py-2">
        <div className="min-w-0">
          <h1 className="truncate text-sm font-semibold text-foreground">
            {title}
          </h1>
          {payload.source_name_at_publish && (
            <p className="truncate text-caption text-muted-foreground">
              {payload.source_name_at_publish}
            </p>
          )}
        </div>
        <CitationChip meta={meta} />
      </header>

      <main className="min-h-0 flex-1 overflow-hidden">
        <EmbedBody payload={payload} embedToken={token} />
      </main>

      <footer className="shrink-0 border-t border-border px-4 py-1.5 text-center text-caption text-muted-foreground">
        {i18nT("Shared via Lodge")}
      </footer>
    </div>
  );
}

export function CitationChip({ meta }: { meta: CitationMetadata | null }) {
  if (!meta) return null;
  const parts: string[] = [];
  if (meta.creators && meta.creators.length > 0) {
    const first = meta.creators[0]?.name;
    const more = meta.creators.length - 1;
    if (first) parts.push(more > 0 ? `${first} et al.` : first);
  }
  if (meta.publication_year) parts.push(String(meta.publication_year));
  if (meta.doi) parts.push(meta.doi);
  if (parts.length === 0) return null;
  return (
    <div
      className="shrink-0 truncate text-caption text-muted-foreground"
      title={parts.join(" · ")}
    >
      {parts.join(" · ")}
    </div>
  );
}

function EmbedLoadingState({ label }: { label: string }) {
  return (
    <div className="flex h-full items-center justify-center bg-background text-xs text-muted-foreground">
      {label}
    </div>
  );
}

export function EmbedBody({
  payload,
  embedToken,
}: {
  payload: EmbedPayload;
  embedToken?: string | null;
}) {
  const body = payload.payload;
  if (!body) {
    // No frozen content — fall back to citation-only view (older
    // publications without a payload, or asset kinds we surface
    // metadata for but don't have a renderer wired up yet).
    return <CitationOnlyBody payload={payload} />;
  }

  if (hasEmbedRenderer(payload.source_type)) {
    const Renderer = EMBED_RENDERERS[payload.source_type];
    return <Renderer body={body} payload={payload} embedToken={embedToken} />;
  }
  return <CitationOnlyBody payload={payload} />;
}

function DocumentWorkspaceBody({ body }: { body: DocumentWorkspacePayload }) {
  const { t: i18nT } = useI18n();
  const text = body.materialized_text;
  if (!text || text.trim().length === 0) {
    return (
      <EmptyState>
        {i18nT("This document workspace publication has no body content.")}
      </EmptyState>
    );
  }
  // ``materialized_text`` is the operator-published body. For
  // ``markdown`` it is the markdown source; for ``blocknote_json``
  // / ``tiptap_json`` it is a plain-text derivation (which is still
  // valid markdown, so headings + lists in the source survive).
  // ``plain_text`` flows through the same renderer because GFM
  // parses plain prose as paragraphs without escaping. ``rel``
  // hardens any link the operator wrote against tab-nabbing inside
  // the iframe.
  return (
    <div className="prose prose-sm dark:prose-invert h-full max-w-none overflow-auto px-6 py-4 text-meta leading-relaxed">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: (props) => (
            <a
              {...props}
              target="_blank"
              rel="noopener noreferrer"
              className="text-primary underline underline-offset-4"
            />
          ),
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}

function SpreadsheetBody({ body }: { body: SpreadsheetPayload }) {
  const { t: i18nT } = useI18n();
  const sheets = spreadsheetPreviewSheets(body.state_json);
  if (sheets.length === 0) {
    return (
      <EmptyState>
        {i18nT("This spreadsheet publication has no visible cells.")}
      </EmptyState>
    );
  }
  return (
    <div className="h-full overflow-auto bg-background px-4 py-3 text-xs">
      <div className="mb-3 flex flex-wrap items-center gap-2 text-caption text-muted-foreground">
        <span className="font-medium text-foreground">
          {body.name ?? i18nT("Published spreadsheet")}
        </span>
        {body.data_source_kind && <span>{body.data_source_kind}</span>}
        <span>
          {sheets.length}{" "}
          {sheets.length === 1 ? i18nT("sheet") : i18nT("sheets")}
        </span>
      </div>
      <div className="space-y-4">
        {sheets.map((sheet) => (
          <section key={sheet.id}>
            <div className="mb-1 text-caption font-medium text-foreground">
              {sheet.name}
            </div>
            <div className="overflow-auto rounded border border-border">
              <table className="min-w-full border-collapse bg-card text-caption">
                <tbody>
                  {sheet.rows.map((row, rowIndex) => (
                    <tr key={rowIndex}>
                      {row.map((cell, cellIndex) => (
                        <td
                          key={`${rowIndex}-${cellIndex}`}
                          className="max-w-48 border border-border px-2 py-1 align-top text-foreground"
                        >
                          {cell}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        ))}
      </div>
    </div>
  );
}

interface SpreadsheetPreviewSheet {
  id: string;
  name: string;
  rows: string[][];
}

function spreadsheetPreviewSheets(
  state: Record<string, unknown> | null | undefined,
): SpreadsheetPreviewSheet[] {
  const sheets = recordValue(state?.sheets);
  if (!sheets) return [];
  const order = Array.isArray(state?.sheetOrder)
    ? state.sheetOrder.map(String).filter((id) => id in sheets)
    : Object.keys(sheets);
  return order
    .map((sheetId) => {
      const sheet = recordValue(sheets[sheetId]);
      if (!sheet) return null;
      const rows = cellRows(recordValue(sheet.cellData));
      if (rows.length === 0) return null;
      return {
        id: sheetId,
        name: typeof sheet.name === "string" ? sheet.name : sheetId,
        rows,
      };
    })
    .filter((sheet): sheet is SpreadsheetPreviewSheet => sheet !== null)
    .slice(0, 5);
}

function cellRows(cellData: Record<string, unknown> | null): string[][] {
  if (!cellData) return [];
  const rowIndexes = Object.keys(cellData)
    .map((key) => Number(key))
    .filter(Number.isInteger)
    .sort((a, b) => a - b)
    .slice(0, 50);
  let maxColumn = 0;
  const rows = rowIndexes.map((rowIndex) => {
    const row = recordValue(cellData[String(rowIndex)]);
    const columnIndexes = Object.keys(row ?? {})
      .map((key) => Number(key))
      .filter(Number.isInteger)
      .sort((a, b) => a - b)
      .slice(0, 20);
    if (columnIndexes.length > 0) {
      maxColumn = Math.max(maxColumn, columnIndexes[columnIndexes.length - 1]);
    }
    const cells: string[] = [];
    for (const colIndex of columnIndexes) {
      const cell = recordValue(row?.[String(colIndex)]);
      cells[colIndex] = formatCellValue(cell?.v);
    }
    return cells;
  });
  return rows.map((row) =>
    Array.from(
      { length: Math.min(maxColumn + 1, 20) },
      (_, index) => row[index] ?? "",
    ),
  );
}

function formatCellValue(value: unknown): string {
  if (value == null) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean")
    return String(value);
  return JSON.stringify(value) ?? "";
}

function recordValue(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object"
    ? (value as Record<string, unknown>)
    : null;
}

function CitationOnlyBody({ payload }: { payload: EmbedPayload }) {
  const { t: i18nT } = useI18n();
  const meta = payload.citation_metadata;
  // Fallback for source types without a renderer or publications
  // missing a payload — show what we have (description + citation
  // fields) so the embed is at least informative rather than blank.
  return (
    <div className="h-full overflow-auto px-4 py-3 text-sm">
      {(payload.description ?? meta?.description) && (
        <p className="leading-relaxed text-foreground/80">
          {payload.description ?? meta?.description}
        </p>
      )}
      {meta && (
        <dl className="mt-3 grid grid-cols-[6rem_1fr] gap-x-3 gap-y-1 text-label">
          {meta.creators && meta.creators.length > 0 && (
            <>
              <dt className="text-foreground">{i18nT("Authors")}</dt>
              <dd className="text-muted-foreground">
                {meta.creators.map((c) => c.name).join(", ")}
              </dd>
            </>
          )}
          {meta.publication_year && (
            <>
              <dt className="text-foreground">{i18nT("Year")}</dt>
              <dd className="text-muted-foreground">{meta.publication_year}</dd>
            </>
          )}
          {meta.publisher && (
            <>
              <dt className="text-foreground">{i18nT("Publisher")}</dt>
              <dd className="text-muted-foreground">{meta.publisher}</dd>
            </>
          )}
          {meta.doi && (
            <>
              <dt className="text-foreground">{i18nT("DOI")}</dt>
              <dd className="text-muted-foreground">{meta.doi}</dd>
            </>
          )}
          {meta.license && (
            <>
              <dt className="text-foreground">{i18nT("License")}</dt>
              <dd className="text-muted-foreground">{meta.license}</dd>
            </>
          )}
        </dl>
      )}
    </div>
  );
}

function EmptyState({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex h-full items-center justify-center px-4 text-center text-xs text-muted-foreground">
      {children}
    </div>
  );
}
