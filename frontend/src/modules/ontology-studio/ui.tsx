/**
 * Ontology Studio design system.
 *
 * One visual grammar for every section, so the studio reads as a single
 * precision instrument rather than seven pages:
 *
 * - `SectionShell` — toolbar (segmented tabs left, actions right) over the
 *   collection, with selected details in a centered modal.
 * - Detail modals preserve the collection beneath them and scroll internally.
 * - Creation and multi-step configuration use `ConfigurationWalkthrough`;
 *   focused detail views are for understanding and editing existing records.
 * - Built on the shared primitives in `components/ui` at compact density
 *   (docs/architecture/ui-design-system.md): pill tabs and search, tonal row fills,
 *   sentence-case labels from the type scale. Semantic status colors come
 *   only from `StatusChip` so states look identical across sections.
 */

import { useRef, type ComponentType, type ReactNode } from "react";
import { IconX, IconLoader2 } from "@tabler/icons-react";
// Type-only dependency in uiHelpers points back here; the runtime edge is
// one-way (ui -> uiHelpers), so this is not a cycle.
import { compactCount } from "./uiHelpers";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { dataTable } from "@/components/ui/data-list";
import { EmptyState as SharedEmptyState } from "@/components/ui/empty-state";
import { Field } from "@/components/ui/field";
import { IconAction } from "@/components/ui/icon-action";
import { SearchField } from "@/components/ui/search-field";
import { ErrorNote as SharedErrorNote } from "@/components/ui/section";
import { SkeletonRows as SharedSkeletonRows } from "@/components/ui/skeleton-patterns";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

// ---------------------------------------------------------------------------
// Section scaffolding

export function SectionShell({
  toolbar,
  children,
  inspector,
}: {
  toolbar?: ReactNode;
  children: ReactNode;
  /** Selected detail modal; rendered only when present. */
  inspector?: ReactNode;
}) {
  return (
    <div className="flex h-full min-h-0 flex-col">
      {toolbar ? (
        <div className="flex shrink-0 items-center gap-2 border-b border-border px-3 py-1.5">
          {toolbar}
        </div>
      ) : null}
      <div className="min-h-0 min-w-0 flex-1 overflow-y-auto">{children}</div>
      {inspector}
    </div>
  );
}

export function SegmentedTabs<K extends string>({
  tabs,
  active,
  onSelect,
}: {
  tabs: ReadonlyArray<{ key: K; label: string; count?: number | null }>;
  active: K;
  onSelect: (key: K) => void;
}) {
  return (
    <div className="flex items-center gap-0.5 rounded-full border p-0.5">
      {tabs.map((tab) => (
        <button
          key={tab.key}
          type="button"
          data-active={active === tab.key}
          onClick={() => onSelect(tab.key)}
          className="flex h-6 items-center gap-1.5 rounded-full px-2.5 text-label font-medium text-muted-foreground transition-colors duration-150 hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring data-[active=true]:bg-surface-active data-[active=true]:text-primary"
        >
          {tab.label}
          {typeof tab.count === "number" && tab.count > 0 ? (
            <span className="text-caption tabular-nums opacity-70">
              {compactCount(tab.count)}
            </span>
          ) : null}
        </button>
      ))}
    </div>
  );
}

export function ToolbarSpacer() {
  return <div className="flex-1" />;
}

export function ToolbarSearch({
  value,
  onChange,
  placeholder,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
}) {
  return (
    <SearchField
      density="compact"
      label={placeholder}
      placeholder={placeholder}
      value={value}
      onValueChange={onChange}
      className="w-52"
    />
  );
}

// ---------------------------------------------------------------------------
// Status language

export type StatusTone =
  "neutral" | "info" | "success" | "warning" | "danger" | "active";

const TONE_CLASSES: Record<StatusTone, string> = {
  neutral: "bg-muted text-muted-foreground",
  info: "bg-blue-500/12 text-blue-700 dark:text-blue-400",
  success: "bg-emerald-500/12 text-emerald-700 dark:text-emerald-400",
  warning: "bg-amber-500/12 text-amber-700 dark:text-amber-400",
  danger: "bg-destructive/10 text-destructive",
  active: "bg-blue-500/12 text-blue-700 dark:text-blue-400",
};

export function StatusChip({
  tone,
  children,
  spinning,
}: {
  tone: StatusTone;
  children: ReactNode;
  spinning?: boolean;
}) {
  return (
    <span
      className={cn(
        "inline-flex h-5 shrink-0 items-center gap-1 whitespace-nowrap rounded-full px-2 text-caption font-medium",
        TONE_CLASSES[tone],
      )}
    >
      {spinning ? <IconLoader2 className="h-3 w-3 animate-spin" /> : null}
      {children}
    </span>
  );
}

// ---------------------------------------------------------------------------
// Focused detail editor

export function Inspector({
  title,
  subtitle,
  actions,
  children,
  onClose,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  const previousFocus = useRef<HTMLElement | null>(null);
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        showCloseButton={false}
        aria-modal="true"
        className="flex w-[calc(100vw_-_2rem)] max-h-[min(85dvh,900px)] min-h-0 flex-col gap-0 overflow-hidden p-0 sm:max-w-3xl"
        onOpenAutoFocus={() => {
          if (
            !previousFocus.current?.isConnected &&
            document.activeElement instanceof HTMLElement
          ) {
            previousFocus.current = document.activeElement;
          }
        }}
        onCloseAutoFocus={(event) => {
          if (previousFocus.current?.isConnected) {
            event.preventDefault();
            previousFocus.current.focus();
          }
        }}
      >
        <div className="flex shrink-0 flex-wrap items-start justify-between gap-2 border-b border-border px-4 py-3">
          <div className="min-w-0 flex-1 basis-48">
            <DialogTitle className="break-words text-heading font-medium">
              {title}
            </DialogTitle>
            <DialogDescription
              className={subtitle ? "break-words text-label" : "sr-only"}
            >
              {subtitle ?? i18nT("Details")}
            </DialogDescription>
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-1.5">
            {actions}
            <DialogClose asChild>
              <IconAction size="compact" label={i18nT("Close")}>
                <IconX className="h-3.5 w-3.5" aria-hidden />
              </IconAction>
            </DialogClose>
          </div>
        </div>
        <div className="min-h-0 overflow-y-auto px-4 py-3">{children}</div>
      </DialogContent>
    </Dialog>
  );
}

export function InspectorSection({
  label,
  children,
  actions,
}: {
  label: string;
  children: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <section className="mb-5">
      <div className="mb-1.5 flex items-center justify-between">
        <h4 className="text-label font-medium text-muted-foreground">
          {label}
        </h4>
        {actions}
      </div>
      {children}
    </section>
  );
}

export function FieldRow({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_minmax(0,1.5fr)] items-baseline gap-3 py-1 text-label">
      <div className="min-w-0 [overflow-wrap:anywhere] text-muted-foreground">
        {label}
      </div>
      <div className="min-w-0 [overflow-wrap:anywhere]">{children}</div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Data table

export interface Column<Row> {
  key: string;
  header: ReactNode;
  className?: string;
  render: (row: Row) => ReactNode;
}

export function DataTable<Row>({
  columns,
  rows,
  rowKey,
  onRowClick,
  selectedKey,
  loading,
  empty,
}: {
  columns: Array<Column<Row>>;
  rows: Row[];
  rowKey: (row: Row) => string;
  onRowClick?: (row: Row) => void;
  selectedKey?: string | null;
  loading?: boolean;
  empty: ReactNode;
}) {
  if (loading && rows.length === 0) return <SkeletonRows />;
  if (!loading && rows.length === 0) return <>{empty}</>;
  return (
    <table className={cn(dataTable.root, "border-collapse text-label")}>
      <thead className={dataTable.head}>
        <tr className="border-b border-border">
          {columns.map((column) => (
            <th
              key={column.key}
              className={cn("px-3 py-1.5 font-medium", column.className)}
            >
              {column.header}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => {
          const key = rowKey(row);
          const selected = selectedKey === key;
          return (
            <tr
              key={key}
              data-selected={selected}
              onClick={onRowClick ? () => onRowClick(row) : undefined}
              className={cn(
                "border-b border-border/60 align-top transition-colors duration-150 data-[selected=true]:bg-surface-selected",
                onRowClick && "cursor-pointer hover:bg-surface-hover",
              )}
            >
              {columns.map((column) => (
                <td
                  key={column.key}
                  className={cn("px-3 py-1.5", column.className)}
                >
                  {column.render(row)}
                </td>
              ))}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export function SkeletonRows({ count = 6 }: { count?: number }) {
  const { t } = useI18n();
  return (
    <SharedSkeletonRows label={t("Loading…")} count={count} density="compact" />
  );
}

export function EmptyState({
  icon,
  title,
  hint,
  action,
}: {
  icon?: ComponentType<{ className?: string }>;
  title: string;
  hint?: string;
  action?: ReactNode;
}) {
  return (
    <SharedEmptyState
      variant="page"
      density="compact"
      icon={icon}
      title={title}
      description={hint}
      action={action}
    />
  );
}

export function ErrorNote({ message }: { message: string }) {
  return (
    <div className="m-3">
      <SharedErrorNote>{message}</SharedErrorNote>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Editor fields (Inspector forms)

export function EditField({
  label,
  children,
  hint,
}: {
  label: string;
  children: ReactNode;
  hint?: string;
}) {
  return (
    <Field label={label} help={hint} className="mb-3">
      {children}
    </Field>
  );
}
