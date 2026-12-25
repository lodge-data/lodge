import { useCallback, useEffect, useMemo, useState } from "react";
import {
  IconArrowRight,
  IconArrowsExchange,
  IconCamera,
  IconDownload,
  IconFileExport,
  IconLoader2,
  IconTrash,
  IconUpload,
} from "@tabler/icons-react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { fieldClass } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { formatDateTime, formatRelativeAge } from "@/lib/format";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  snapshotTitle,
  type OntologySnapshot,
  type OntologySnapshotDetail,
} from "@/modules/admin/ontologySnapshotTypes";
import type { MigrationRenameTarget } from "@/modules/admin/ontologyVocabulary/tabs";

import {
  fetchEntityTypes,
  isSectionTab,
  listRelationshipTypes,
  type EntityType,
  type LibrarySubTab,
  type RelationshipTypeRead,
  type StudioSectionProps,
} from "./api";
import {
  SnapshotEntityList,
  SnapshotRelationshipList,
} from "./SnapshotTypeLists";
import { SubTabBar } from "./SubTabBar";
import {
  DataTable,
  EmptyState,
  ErrorNote,
  FieldRow,
  Inspector,
  InspectorSection,
  SectionShell,
  SegmentedTabs,
  SkeletonRows,
  StatusChip,
  ToolbarSpacer,
  type Column,
} from "./ui";
import { useNavSyncedTab } from "./useNavSyncedTab";
import {
  defineSourceText,
  useI18n,
  defineText,
  getActiveLocale,
} from "@/lib/i18n";

import type { LocalizedText } from "@/lib/i18n";

const LIBRARY_SUB_TABS = [
  { key: "snapshots", label: defineText("Snapshots"), icon: IconCamera },
  {
    key: "import-export",
    label: defineText("Import / Export"),
    icon: IconFileExport,
  },
  { key: "migrate", label: defineText("Migrate"), icon: IconArrowsExchange },
] as const;

function isLibrarySubTab(value: string | undefined): value is LibrarySubTab {
  return isSectionTab("library", value);
}

/**
 * The vocabulary lifecycle tools: reference snapshots, OWL/RDF import/export, and
 * name migration with backfill. An inbound navigate of the shape
 * { tab: "migrate", entityType } preselects the migrate tab and seeds the rename
 * source, so a "Rename with backfill" cross-link from the schema tables lands
 * with the entity type already chosen.
 */
export function LibrarySection({
  projectId,
  refreshToken,
  navigatePayload,
}: StudioSectionProps) {
  const { t: i18nT } = useI18n();
  const navTab = navigatePayload?.tab;
  const [activeTab, setActiveTab] = useNavSyncedTab(
    navTab,
    isLibrarySubTab,
    "snapshots",
  );

  // The navigate payload only ever carries an entity type, so a rename target
  // sourced from it is always an entity-type rename.
  const navEntityType = navigatePayload?.entityType;
  const initialRename = useMemo<MigrationRenameTarget | null>(() => {
    if (navTab === "migrate" && navEntityType) {
      return { kind: "entity-type", name: navEntityType };
    }
    return null;
  }, [navTab, navEntityType]);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <SubTabBar
        tabs={LIBRARY_SUB_TABS.map((item) => ({
          ...item,
          label: i18nT(item.label),
        }))}
        active={activeTab}
        onSelect={setActiveTab}
      />
      <div className="flex min-h-0 flex-1 flex-col">
        {activeTab === "snapshots" ? (
          <SnapshotsPanel projectId={projectId} refreshToken={refreshToken} />
        ) : null}
        {activeTab === "import-export" ? (
          <ImportExportPanel projectId={projectId} />
        ) : null}
        {activeTab === "migrate" ? (
          <MigratePanel
            projectId={projectId}
            refreshToken={refreshToken}
            initialRename={initialRename}
          />
        ) : null}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Snapshots — capture, list/filter, inspect, delete

type SnapshotFilter = "all" | "labeled" | "empty";

function SnapshotsPanel({
  projectId,
  refreshToken,
}: {
  projectId: string;
  refreshToken: number;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [items, setItems] = useState<OntologySnapshot[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<OntologySnapshotDetail | null>(null);
  const [filter, setFilter] = useState<SnapshotFilter>("all");
  const [loading, setLoading] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [label, setLabel] = useState("");
  const [capturing, setCapturing] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const load = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    setError(null);
    try {
      const rows =
        (await apiFetch<OntologySnapshot[]>(
          `/admin/ontology-snapshots?project_id=${projectId}`,
        )) ?? [];
      setItems(rows);
      setSelectedId((current) =>
        current && rows.some((row) => row.id === current) ? current : null,
      );
    } catch (e: unknown) {
      setError(
        e instanceof Error
          ? e.message
          : defineSourceText("Failed to load snapshots"),
      );
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    setDetail(null);
    void load();
  }, [load, refreshToken]);

  const loadDetail = useCallback(async () => {
    if (!projectId || !selectedId) {
      setDetail(null);
      return;
    }
    setDetailLoading(true);
    try {
      setDetail(
        await apiFetch<OntologySnapshotDetail>(
          `/admin/ontology-snapshots/${selectedId}?project_id=${projectId}`,
        ),
      );
    } catch (e: unknown) {
      toast.error(
        e instanceof Error ? e.message : i18nT("Failed to load snapshot"),
      );
      setDetail(null);
    } finally {
      setDetailLoading(false);
    }
  }, [i18nT, projectId, selectedId]);

  useEffect(() => {
    void loadDetail();
  }, [loadDetail]);

  const filtered = useMemo(
    () =>
      items.filter((item) => {
        if (filter === "labeled") return Boolean(item.label);
        if (filter === "empty")
          return (
            item.entity_type_count === 0 && item.relationship_type_count === 0
          );
        return true;
      }),
    [filter, items],
  );

  const filterCounts = useMemo(
    () => ({
      all: items.length,
      labeled: items.filter((item) => Boolean(item.label)).length,
      empty: items.filter(
        (item) =>
          item.entity_type_count === 0 && item.relationship_type_count === 0,
      ).length,
    }),
    [items],
  );

  const selected = items.find((item) => item.id === selectedId) ?? null;

  async function handleCapture() {
    if (!projectId || capturing) return;
    setCapturing(true);
    try {
      const row = await apiFetch<OntologySnapshotDetail>(
        "/admin/ontology-snapshots",
        {
          method: "POST",
          body: JSON.stringify({
            project_id: projectId,
            label: label.trim() || null,
          }),
        },
      );
      toast.success(i18nT("Snapshot captured"));
      setLabel("");
      setSelectedId(row.id);
      await load();
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Failed to capture"));
    } finally {
      setCapturing(false);
    }
  }

  async function handleDelete(item: OntologySnapshot) {
    const ok = await confirm({
      title: defineText('Delete snapshot "{value0}"?', {
        value0: snapshotTitle(item),
      }),
      description: i18nT(
        "This removes the saved reference copy. It does not change the current Data Map.",
      ),
      confirmLabel: i18nT("Delete"),
      variant: "destructive",
    });
    if (!ok) return;
    setDeleting(true);
    try {
      await apiFetch(
        `/admin/ontology-snapshots/${item.id}?project_id=${projectId}`,
        {
          method: "DELETE",
        },
      );
      toast.success(i18nT("Snapshot deleted"));
      if (selectedId === item.id) {
        setSelectedId(null);
        setDetail(null);
      }
      await load();
    } catch (e: unknown) {
      toast.error(
        e instanceof Error ? e.message : i18nT("Failed to delete snapshot"),
      );
    } finally {
      setDeleting(false);
    }
  }

  const columns: Array<Column<OntologySnapshot>> = [
    {
      key: "name",
      header: defineSourceText("Snapshot"),
      render: (row) => (
        <span className="font-medium">{snapshotTitle(row)}</span>
      ),
    },
    {
      key: "entities",
      header: defineSourceText("Kinds"),
      className: "text-right tabular-nums",
      render: (row) => row.entity_type_count.toLocaleString(getActiveLocale()),
    },
    {
      key: "relationships",
      header: defineSourceText("Rel. types"),
      className: "text-right tabular-nums",
      render: (row) =>
        row.relationship_type_count.toLocaleString(getActiveLocale()),
    },
    {
      key: "captured",
      header: defineSourceText("Captured"),
      className: "text-right text-muted-foreground",
      render: (row) => formatRelativeAge(row.captured_at),
    },
  ];

  const toolbar = (
    <>
      <SegmentedTabs
        tabs={[
          { key: "all", label: i18nT("All"), count: filterCounts.all },
          {
            key: "labeled",
            label: i18nT("Labeled"),
            count: filterCounts.labeled,
          },
          { key: "empty", label: i18nT("Empty"), count: filterCounts.empty },
        ]}
        active={filter}
        onSelect={setFilter}
      />
      <ToolbarSpacer />
      <Input
        value={label}
        onChange={(event) => setLabel(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter") void handleCapture();
        }}
        placeholder={i18nT("Label, e.g. pre-import")}
        className="h-7 w-48 text-xs"
      />
      <Button
        size="sm"
        className="h-7"
        onClick={() => void handleCapture()}
        disabled={capturing || !projectId}
      >
        {capturing ? (
          <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
        ) : (
          <IconCamera className="h-3.5 w-3.5" />
        )}{" "}
        {i18nRich("Capture")}
      </Button>
    </>
  );

  const inspector = selected ? (
    <Inspector
      title={snapshotTitle(selected)}
      subtitle={defineSourceText("Captured {value0}", {
        value0: formatDateTime(selected.captured_at),
      })}
      onClose={() => setSelectedId(null)}
      actions={
        <Button
          variant="ghost"
          size="sm"
          className="h-7 px-2 text-xs text-destructive hover:text-destructive"
          onClick={() => void handleDelete(selected)}
          disabled={deleting}
        >
          {deleting ? (
            <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <IconTrash className="h-3.5 w-3.5" />
          )}{" "}
          {i18nT("{value0} Delete", { value0: " " })}
        </Button>
      }
    >
      <InspectorSection label={defineSourceText("Summary")}>
        <FieldRow label={defineSourceText("Captured")}>
          {formatDateTime(selected.captured_at)}
        </FieldRow>
        <FieldRow label={defineSourceText("Captured by")}>
          {selected.captured_by ?? i18nT("unknown")}
        </FieldRow>
        <FieldRow label={defineSourceText("Kinds")}>
          <span className="tabular-nums">{selected.entity_type_count}</span>
        </FieldRow>
        <FieldRow label={defineSourceText("Link kinds")}>
          <span className="tabular-nums">
            {selected.relationship_type_count}
          </span>
        </FieldRow>
      </InspectorSection>

      {detailLoading ? (
        <SkeletonRows count={4} />
      ) : (
        <>
          <InspectorSection
            label={defineSourceText("Kinds ({value0})", {
              value0: detail?.snapshot.entity_types?.length ?? 0,
            })}
          >
            <SnapshotEntityList items={detail?.snapshot.entity_types ?? []} />
          </InspectorSection>
          <InspectorSection
            label={defineSourceText("Link kinds ({value0})", {
              value0: detail?.snapshot.relationship_types?.length ?? 0,
            })}
          >
            <SnapshotRelationshipList
              items={detail?.snapshot.relationship_types ?? []}
            />
          </InspectorSection>
        </>
      )}
    </Inspector>
  ) : undefined;

  return (
    <SectionShell toolbar={toolbar} inspector={inspector}>
      {error ? <ErrorNote message={error} /> : null}
      <DataTable
        columns={columns}
        rows={filtered}
        rowKey={(row) => row.id}
        onRowClick={(row) => setSelectedId(row.id)}
        selectedKey={selectedId}
        loading={loading}
        empty={
          <EmptyState
            icon={IconCamera}
            title={
              items.length === 0
                ? i18nT("No snapshots yet")
                : i18nT("No snapshots match this filter")
            }
            hint={
              items.length === 0
                ? defineSourceText(
                    "Save a reference copy of the current kinds and link kinds for audit and comparison.",
                  )
                : undefined
            }
          />
        }
      />
    </SectionShell>
  );
}

const EXPORT_FORMATS = ["turtle", "rdfxml", "json-ld", "n-triples"] as const;
const IMPORT_FORMATS = ["turtle", "json-ld", "n-triples"] as const;
const MAX_IMPORT_BYTES = 100 * 1024 * 1024;

type ExportFormat = (typeof EXPORT_FORMATS)[number];
type ImportFormat = (typeof IMPORT_FORMATS)[number];

interface ImportResult {
  types_created: string[];
  types_skipped: string[];
  relationships_created: string[];
  relationships_skipped: string[];
  warnings: string[];
}

function formatLabel(format: string): string {
  if (format === "rdfxml") return defineSourceText("RDF/XML");
  if (format === "json-ld") return defineSourceText("JSON-LD");
  if (format === "n-triples") return defineSourceText("N-Triples");
  return defineSourceText("Turtle");
}

function formatBytes(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} bytes`;
}

function fileExtension(format: ExportFormat): string {
  if (format === "rdfxml") return "rdf";
  if (format === "json-ld") return "jsonld";
  if (format === "n-triples") return "nt";
  return "ttl";
}

function ImportExportPanel({ projectId }: { projectId: string }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [exportFormat, setExportFormat] = useState<ExportFormat>("turtle");
  const [includeDeprecated, setIncludeDeprecated] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [importFormat, setImportFormat] = useState<ImportFormat>("turtle");
  const [importData, setImportData] = useState("");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [conflictPolicy, setConflictPolicy] = useState<"skip" | "error">(
    "skip",
  );
  const [importing, setImporting] = useState(false);
  const [isDragging, setIsDragging] = useState(false);
  const [importResult, setImportResult] = useState<ImportResult | null>(null);

  const importBytes = useMemo(
    () => selectedFile?.size ?? new Blob([importData]).size,
    [importData, selectedFile],
  );

  async function handleExport() {
    if (!projectId || exporting) return;
    setExporting(true);
    try {
      const params = new URLSearchParams({
        project_id: projectId,
        format: exportFormat,
        include_deprecated: String(includeDeprecated),
      });
      const res = await fetch(`/api/admin/ontology/owl/export?${params}`, {
        credentials: "include",
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: res.statusText }));
        throw new Error(err.detail ?? res.statusText);
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `ontology.${fileExtension(exportFormat)}`;
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 100);
      toast.success(i18nT("Export downloaded"));
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Export failed"));
    } finally {
      setExporting(false);
    }
  }

  async function importFile(): Promise<ImportResult> {
    if (!selectedFile)
      throw new Error(defineSourceText("Choose a file to import"));
    const form = new FormData();
    form.append("project_id", projectId);
    form.append("format", importFormat);
    form.append("conflict_policy", conflictPolicy);
    form.append("file", selectedFile);
    const res = await fetch("/api/admin/ontology/owl/import-file", {
      method: "POST",
      credentials: "include",
      body: form,
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(err.detail ?? res.statusText);
    }
    return (await res.json()) as ImportResult;
  }

  function importPastedContent(): Promise<ImportResult> {
    return apiFetch<ImportResult>("/admin/ontology/owl/import", {
      method: "POST",
      body: JSON.stringify({
        project_id: projectId,
        format: importFormat,
        data: importData,
        conflict_policy: conflictPolicy,
      }),
    });
  }

  async function handleImport() {
    if (!projectId || importing) return;
    if (!selectedFile && !importData.trim()) return;
    if (importBytes > MAX_IMPORT_BYTES) {
      toast.error(
        i18nT("Import exceeds {value0}", {
          value0: formatBytes(MAX_IMPORT_BYTES),
        }),
      );
      return;
    }
    setImporting(true);
    setImportResult(null);
    try {
      const result = selectedFile
        ? await importFile()
        : await importPastedContent();
      setImportResult(result);
      toast.success(
        i18nT(
          "Kinds imported: {value0}; link kinds imported: {value1}",
          {
            value0: result.types_created.length,
            value1: result.relationships_created.length,
          },
        ),
      );
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Import failed"));
    } finally {
      setImporting(false);
    }
  }

  function selectImportFile(file: File | null) {
    setSelectedFile(file);
    if (file) {
      setImportData("");
      if (file.size > MAX_IMPORT_BYTES) {
        toast.error(
          i18nT("Import exceeds {value0}", {
            value0: formatBytes(MAX_IMPORT_BYTES),
          }),
        );
      }
    }
  }

  return (
    <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
      <section className="rounded-xl border p-4">
        <h3 className="text-label font-medium text-muted-foreground">
          {i18nT("Export Data Map")}
        </h3>
        <p className="mt-1 text-xs text-muted-foreground">
          {i18nT(
            "Download this project's kinds and link kinds for other tools.",
          )}
        </p>
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <select
            className="h-8 rounded-md border border-border bg-background px-2 text-sm"
            value={exportFormat}
            onChange={(event) =>
              setExportFormat(event.target.value as ExportFormat)
            }
            aria-label={i18nT("Export format")}
          >
            {EXPORT_FORMATS.map((format) => (
              <option key={format} value={format}>
                {formatLabel(format)}
              </option>
            ))}
          </select>
          <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <input
              type="checkbox"
              checked={includeDeprecated}
              onChange={(event) => setIncludeDeprecated(event.target.checked)}
              className="accent-primary"
            />
            {i18nT("Include retired")}
          </label>
          <Button
            size="sm"
            onClick={() => void handleExport()}
            disabled={exporting}
          >
            {exporting ? (
              <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <IconDownload className="h-3.5 w-3.5" />
            )}{" "}
            {i18nT("{value0} Export", { value0: " " })}
          </Button>
        </div>
      </section>

      <section className="rounded-xl border p-4">
        <h3 className="text-label font-medium text-muted-foreground">
          {i18nT("Import Data Map")}
        </h3>
        <p className="mt-1 text-xs text-muted-foreground">
          {i18nT(
            "Upload a Turtle, JSON-LD, or N-Triples file, or paste a snippet. Lodge creates the kinds and link kinds in this project.",
          )}
        </p>
        <div className="mt-3 grid gap-3 lg:grid-cols-[minmax(0,1fr)_240px]">
          <label
            className={`rounded-md border border-dashed px-3 py-4 transition ${
              isDragging
                ? "selection-glass"
                : "border-border hover:border-muted-foreground/50"
            }`}
            onDragOver={(event) => {
              event.preventDefault();
              setIsDragging(true);
            }}
            onDragEnter={(event) => {
              event.preventDefault();
              setIsDragging(true);
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={(event) => {
              event.preventDefault();
              setIsDragging(false);
              selectImportFile(event.dataTransfer.files[0] ?? null);
            }}
          >
            <span className="block text-sm font-medium">
              {i18nT("Data Map file")}
            </span>
            <span className="mt-1 block text-xs text-muted-foreground">
              {i18nRich("Drop a file here, or choose one. Up to {value0}.", {
                value0: formatBytes(MAX_IMPORT_BYTES),
              })}
            </span>
            <input
              className="mt-3 block w-full text-xs"
              type="file"
              accept=".ttl,.jsonld,.json,.nt,text/turtle,application/ld+json,application/n-triples"
              onChange={(event) =>
                selectImportFile(event.target.files?.[0] ?? null)
              }
            />
            {selectedFile ? (
              <p className="mt-2 text-xs text-muted-foreground">
                {i18nRich("Selected {value0} ( {value1} )", {
                  value0: selectedFile.name,
                  value1: formatBytes(selectedFile.size),
                })}
              </p>
            ) : null}
          </label>
          <div className="space-y-2">
            <label className="block text-label font-medium text-muted-foreground">
              {i18nRich("Format")}
              <select
                className={`${fieldClass} mt-1`}
                value={importFormat}
                onChange={(event) =>
                  setImportFormat(event.target.value as ImportFormat)
                }
              >
                {IMPORT_FORMATS.map((format) => (
                  <option key={format} value={format}>
                    {formatLabel(format)}
                  </option>
                ))}
              </select>
            </label>
            <label className="block text-label font-medium text-muted-foreground">
              {i18nRich("Existing names")}
              <select
                className={`${fieldClass} mt-1`}
                value={conflictPolicy}
                onChange={(event) =>
                  setConflictPolicy(event.target.value as "skip" | "error")
                }
              >
                <option value="skip">{i18nT("Skip existing names")}</option>
                <option value="error">{i18nT("Stop on existing names")}</option>
              </select>
            </label>
          </div>
        </div>
        <textarea
          className="mt-3 max-h-48 w-full rounded-md border border-border bg-background px-2 py-1.5 font-mono text-xs"
          rows={6}
          placeholder={i18nT(
            "Optional: paste a small Turtle, JSON-LD, or N-Triples snippet instead of choosing a file.",
          )}
          value={importData}
          onChange={(event) => {
            setImportData(event.target.value);
            if (event.target.value.trim()) setSelectedFile(null);
          }}
        />
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <Button
            size="sm"
            onClick={() => void handleImport()}
            disabled={importing || (!selectedFile && !importData.trim())}
          >
            {importing ? (
              <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <IconUpload className="h-3.5 w-3.5" />
            )}{" "}
            {i18nT("{value0} Import", { value0: " " })}
          </Button>
          {importBytes > 0 ? (
            <span className="text-xs text-muted-foreground">
              {i18nRich("Ready to import {value0}", {
                value0: formatBytes(importBytes),
              })}
            </span>
          ) : null}
        </div>

        {importResult ? (
          <div className="mt-3 space-y-1.5 rounded-md border border-border p-3 text-xs">
            <div className="flex items-center gap-2">
              <StatusChip tone="success">{i18nT("Import result")}</StatusChip>
              <span className="text-muted-foreground">
                {i18nRich(
                  "Created {entityCount, plural, one {# kind} other {# kinds}} and {relationshipCount, plural, one {# link kind} other {# link kinds}}.",
                  {
                    entityCount: importResult.types_created.length,
                    relationshipCount:
                      importResult.relationships_created.length,
                  },
                )}
              </span>
            </div>
            {importResult.types_skipped.length > 0 ? (
              <p className="text-muted-foreground">
                {i18nRich("Skipped kinds: {value0}", {
                  value0: importResult.types_skipped.join(", "),
                })}
              </p>
            ) : null}
            {importResult.relationships_skipped.length > 0 ? (
              <p className="text-muted-foreground">
                {i18nRich("Skipped links: {value0}", {
                  value0: importResult.relationships_skipped.join(", "),
                })}
              </p>
            ) : null}
            {importResult.warnings.map((warning) => (
              <p key={warning} className="text-amber-600 dark:text-amber-400">
                {i18nRich("Warning: {value0}", { value0: warning })}
              </p>
            ))}
          </div>
        ) : null}
      </section>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Migrate — rename types and properties with transactional backfill

interface MigrationResult {
  entities_updated?: number;
  relationships_updated?: number;
  relationship_endpoints_updated?: number;
  rules_updated?: number;
  project_schemas_updated?: number;
}

type MigrationType =
  | "entity-type-rename"
  | "relationship-type-rename"
  | "entity-type-property-rename";

function formatMigrationResult(result: MigrationResult): string {
  return (
    Object.entries(result)
      .filter(([, value]) => value != null && value > 0)
      .map(([key, value]) => `${key.replace(/_/g, " ")}: ${value}`)
      .join(" · ") || "No rows affected"
  );
}

function getPropertyName(property: Record<string, unknown>): string {
  return typeof property.name === "string" ? property.name : "";
}

function MigratePanel({
  projectId,
  refreshToken,
  initialRename,
}: {
  projectId: string;
  refreshToken: number;
  initialRename: MigrationRenameTarget | null;
}) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [entityTypes, setEntityTypes] = useState<EntityType[]>([]);
  const [relationshipTypes, setRelationshipTypes] = useState<
    RelationshipTypeRead[]
  >([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState<MigrationType | null>(null);

  const [entityOld, setEntityOld] = useState("");
  const [entityNew, setEntityNew] = useState("");
  const [entityResult, setEntityResult] = useState<MigrationResult | null>(
    null,
  );

  const [relOld, setRelOld] = useState("");
  const [relNew, setRelNew] = useState("");
  const [relResult, setRelResult] = useState<MigrationResult | null>(null);

  const [propType, setPropType] = useState("");
  const [propOld, setPropOld] = useState("");
  const [propNew, setPropNew] = useState("");
  const [propResult, setPropResult] = useState<MigrationResult | null>(null);

  const load = useCallback(async () => {
    if (!projectId) {
      setEntityTypes([]);
      setRelationshipTypes([]);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const [entities, relationships] = await Promise.all([
        fetchEntityTypes(projectId),
        listRelationshipTypes({ projectId, includeDeprecated: true }),
      ]);
      setEntityTypes(entities ?? []);
      setRelationshipTypes(relationships ?? []);
    } catch (e: unknown) {
      setError(
        e instanceof Error
          ? e.message
          : defineSourceText("Failed to load ontology definitions"),
      );
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load, refreshToken]);

  // Prefill from a "Rename with backfill" cross-link on the schema tables.
  useEffect(() => {
    if (!initialRename) return;
    if (initialRename.kind === "entity-type") setEntityOld(initialRename.name);
    else setRelOld(initialRename.name);
  }, [initialRename]);

  const selectedPropType =
    entityTypes.find((type) => type.name === propType) ?? null;
  const propertyOptions =
    selectedPropType?.properties
      .map(getPropertyName)
      .filter((name) => name.length > 0) ?? [];

  const runMigration = useCallback(
    async ({
      type,
      body,
      confirmTitle,
      confirmDescription,
      onSuccess,
    }: {
      type: MigrationType;
      body: Record<string, string>;
      confirmTitle: string;
      confirmDescription: string;
      onSuccess: (result: MigrationResult) => void;
    }) => {
      const ok = await confirm({
        title: confirmTitle,
        description: confirmDescription,
        confirmLabel: i18nT("Apply migration"),
      });
      if (!ok) return;
      setRunning(type);
      try {
        const result = await apiFetch<MigrationResult>(
          `/admin/ontology/migration/${type}`,
          {
            method: "POST",
            body: JSON.stringify({ ...body, project_id: projectId }),
          },
        );
        onSuccess(result);
        toast.success(i18nT("Migration applied"));
        await load();
      } catch (e: unknown) {
        toast.error(e instanceof Error ? e.message : i18nT("Migration failed"));
      } finally {
        setRunning(null);
      }
    },
    [confirm, i18nT, load, projectId],
  );

  function selectPropType(name: string) {
    setPropType(name);
    const nextType = entityTypes.find((type) => type.name === name);
    setPropOld(nextType?.properties.map(getPropertyName).find(Boolean) ?? "");
  }

  return (
    <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
      {error ? <ErrorNote message={error} /> : null}
      <p className="text-xs text-muted-foreground">
        {i18nT(
          "Select the existing ontology element to migrate, then enter the new stable name. Each migration backfills records and project schemas in one transaction. {value0}",
          { value0: loading ? i18nT(" Loading current definitions…") : "" },
        )}
      </p>

      <MigrationCard
        title={i18nT("Rename entity type")}
        description={defineSourceText(
          "Updates entities, relationship endpoints, resolution rules, and project ontology schemas that reference the selected type. Actions and pipelines targeting this type are NOT carried over: they keep the old name and stop matching it.",
        )}
        fromLabel={defineSourceText("Current entity type")}
        toLabel={defineSourceText("New stable name")}
        toPlaceholder="research_funder"
        fromValue={entityOld}
        toValue={entityNew}
        onFromChange={setEntityOld}
        onToChange={setEntityNew}
        options={entityTypes.map((type) => ({
          value: type.name,
          label: defineText("{value0} ({value1})", {
            value0: type.display_name,
            value1: type.name,
          }),
        }))}
        running={running === "entity-type-rename"}
        disabled={
          running !== null ||
          !entityOld ||
          !entityNew.trim() ||
          entityOld === entityNew.trim()
        }
        onApply={() =>
          void runMigration({
            type: "entity-type-rename",
            body: { old_name: entityOld, new_name: entityNew.trim() },
            confirmTitle: `Rename "${entityOld}"?`,
            confirmDescription: defineSourceText(
              "This updates stored entities, relationship endpoints, resolution rules, and schemas that reference this entity type. Actions and pipelines targeting it are not updated and will stop matching it, so re-point them afterwards.",
            ),
            onSuccess: (result) => {
              setEntityResult(result);
              setEntityOld("");
              setEntityNew("");
            },
          })
        }
        result={entityResult}
      />

      <MigrationCard
        title={i18nT("Rename relationship type")}
        description={defineSourceText(
          "Updates relationship records and project ontology schemas that use the selected relationship type.",
        )}
        fromLabel={defineSourceText("Current relationship type")}
        toLabel={defineSourceText("New stable name")}
        toPlaceholder="funded_by"
        fromValue={relOld}
        toValue={relNew}
        onFromChange={setRelOld}
        onToChange={setRelNew}
        options={relationshipTypes.map((type) => ({
          value: type.name,
          label: defineText("{value0} ({value1})", {
            value0: type.display_name,
            value1: type.name,
          }),
        }))}
        running={running === "relationship-type-rename"}
        disabled={
          running !== null ||
          !relOld ||
          !relNew.trim() ||
          relOld === relNew.trim()
        }
        onApply={() =>
          void runMigration({
            type: "relationship-type-rename",
            body: { old_name: relOld, new_name: relNew.trim() },
            confirmTitle: `Rename "${relOld}"?`,
            confirmDescription: defineSourceText(
              "This updates relationship records and schemas that reference this relationship type.",
            ),
            onSuccess: (result) => {
              setRelResult(result);
              setRelOld("");
              setRelNew("");
            },
          })
        }
        result={relResult}
      />

      <section className="rounded-xl border p-4">
        <h3 className="text-label font-medium text-muted-foreground">
          {i18nT("Rename entity type property")}
        </h3>
        <p className="mt-1 text-xs text-muted-foreground">
          {i18nT(
            "Select the entity type first so the current property list comes from the active ontology definition.",
          )}
        </p>
        <div className="mt-3 flex flex-wrap items-end gap-2">
          <label className="flex min-w-52 flex-1 flex-col gap-1">
            <span className="text-label font-medium text-muted-foreground">
              {i18nT("Kind")}
            </span>
            <select
              className={fieldClass}
              value={propType}
              onChange={(event) => selectPropType(event.target.value)}
            >
              <option value="">{i18nT("Select an entity type")}</option>
              {entityTypes.map((type) => (
                <option key={type.id} value={type.name}>
                  {type.display_name} ({type.name})
                </option>
              ))}
            </select>
          </label>
          <label className="flex min-w-44 flex-1 flex-col gap-1">
            <span className="text-label font-medium text-muted-foreground">
              {i18nT("Current property")}
            </span>
            <select
              className={fieldClass}
              value={propOld}
              onChange={(event) => setPropOld(event.target.value)}
              disabled={!selectedPropType}
            >
              <option value="">{i18nT("Select a property")}</option>
              {propertyOptions.map((name) => (
                <option key={name} value={name}>
                  {name.replace(/_/g, " ")} ({name})
                </option>
              ))}
            </select>
          </label>
          <label className="flex min-w-44 flex-1 flex-col gap-1">
            <span className="text-label font-medium text-muted-foreground">
              {i18nT("New property key")}
            </span>
            <Input
              className="h-8 text-sm"
              placeholder={i18nT("grant_identifier")}
              value={propNew}
              onChange={(event) => setPropNew(event.target.value)}
            />
          </label>
          <Button
            size="sm"
            className="h-8"
            onClick={() =>
              void runMigration({
                type: "entity-type-property-rename",
                body: {
                  type_name: propType,
                  old_property: propOld,
                  new_property: propNew.trim(),
                },
                confirmTitle: `Rename "${propOld}" on "${propType}"?`,
                confirmDescription: defineSourceText(
                  "This updates the property definition and stored entity metadata for the selected entity type.",
                ),
                onSuccess: (result) => {
                  setPropResult(result);
                  setPropType("");
                  setPropOld("");
                  setPropNew("");
                },
              })
            }
            disabled={
              running !== null ||
              !propType ||
              !propOld ||
              !propNew.trim() ||
              propOld === propNew.trim()
            }
          >
            {running === "entity-type-property-rename" ? (
              <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
            ) : null}{" "}
            {i18nT("{value0} Apply", { value0: " " })}
          </Button>
        </div>
        {selectedPropType && propertyOptions.length === 0 ? (
          <p className="mt-2 text-xs text-muted-foreground">
            {i18nT(
              "This entity type has no configurable properties to migrate.",
            )}
          </p>
        ) : null}
        <MigrationResultBanner result={propResult} />
      </section>
    </div>
  );
}

function MigrationCard({
  title,
  description,
  fromLabel,
  toLabel,
  toPlaceholder,
  fromValue,
  toValue,
  onFromChange,
  onToChange,
  options,
  running,
  disabled,
  onApply,
  result,
}: {
  title: LocalizedText;
  description: LocalizedText;
  fromLabel: string;
  toLabel: string;
  toPlaceholder: string;
  fromValue: string;
  toValue: string;
  onFromChange: (value: string) => void;
  onToChange: (value: string) => void;
  options: Array<{ value: string; label: LocalizedText }>;
  running: boolean;
  disabled: boolean;
  onApply: () => void;
  result: MigrationResult | null;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <section className="rounded-xl border p-4">
      <h3 className="text-label font-medium text-muted-foreground">
        {i18nT(title)}
      </h3>
      <p className="mt-1 text-xs text-muted-foreground">{i18nT(description)}</p>
      <div className="mt-3 flex flex-wrap items-end gap-2">
        <label className="flex min-w-52 flex-1 flex-col gap-1">
          <span className="text-label font-medium text-muted-foreground">
            {fromLabel}
          </span>
          <select
            className={fieldClass}
            value={fromValue}
            onChange={(event) => onFromChange(event.target.value)}
          >
            <option value="">{i18nT("Select…")}</option>
            {options.map((option) => (
              <option key={option.value} value={option.value}>
                {i18nT(option.label)}
              </option>
            ))}
          </select>
        </label>
        <IconArrowRight className="mb-2 h-4 w-4 shrink-0 text-muted-foreground" />
        <label className="flex min-w-44 flex-1 flex-col gap-1">
          <span className="text-label font-medium text-muted-foreground">
            {toLabel}
          </span>
          <Input
            className="h-8 text-sm"
            placeholder={toPlaceholder}
            value={toValue}
            onChange={(event) => onToChange(event.target.value)}
          />
        </label>
        <Button size="sm" className="h-8" onClick={onApply} disabled={disabled}>
          {running ? (
            <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
          ) : null}{" "}
          {i18nRich("Apply")}
        </Button>
      </div>
      <MigrationResultBanner result={result} />
    </section>
  );
}

function MigrationResultBanner({ result }: { result: MigrationResult | null }) {
  const { t: i18nT } = useI18n();
  if (!result) return null;
  return (
    <div className="mt-3 flex items-center gap-2 text-xs">
      <StatusChip tone="success">{i18nT("Applied")}</StatusChip>
      <span className="text-muted-foreground">
        {formatMigrationResult(result)}
      </span>
    </div>
  );
}
