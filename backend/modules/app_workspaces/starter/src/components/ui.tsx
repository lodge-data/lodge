/** The pieces a Lodge app is made of. Restyle or extend them here, for every screen at once. */
import { useEffect, useState, type ReactNode } from 'react';
import { lodgeRef } from '@lodge/sdk';
import { Box, icons, Search, X, type LucideIcon } from 'lucide-react';

const ICON_NAMES: Record<string, string> = {
  building: 'Building2',
  'building-factory': 'Factory',
  'building-store': 'Store',
  'building-warehouse': 'Warehouse',
  checklist: 'ListChecks',
  file: 'FileText',
  'list-details': 'LayoutList',
  tool: 'Wrench',
  world: 'Globe',
};

/** The icon a record type carries in Lodge. */
export function typeIcon(key?: string | null): LucideIcon {
  if (!key) return Box;
  const pascal = key.replace(/(^|-)(\w)/g, (_match, _dash, letter: string) => letter.toUpperCase());
  const catalog = icons as Record<string, LucideIcon>;
  return catalog[ICON_NAMES[key] ?? pascal] ?? Box;
}

/** One color per meaning, the same everywhere it appears. */
export const toneAt = (index: number): string => `var(--chart-${(index % 5) + 1})`;

export function IconTile({ icon: Icon, tone }: { icon: LucideIcon; tone: string }) {
  return (
    <span
      aria-hidden
      className="grid size-9 shrink-0 place-items-center rounded-lg"
      style={{ color: tone, background: `color-mix(in oklab, ${tone} 15%, transparent)` }}
    >
      <Icon size={18} />
    </span>
  );
}

export type Tile = {
  id: string;
  label: string;
  value: ReactNode;
  icon: LucideIcon;
  tone: string;
  onClick?: () => void;
};

/** A row of figures. */
export function Tiles({ tiles }: { tiles: Tile[] }) {
  const box = 'flex items-center gap-3 rounded-lg border border-border bg-card p-4 text-left';
  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(170px,1fr))] gap-3">
      {tiles.map((tile) => {
        const body = (
          <>
            <IconTile icon={tile.icon} tone={tile.tone} />
            <span className="min-w-0">
              <span className="block truncate text-xs text-muted-foreground">{tile.label}</span>
              <span className="block text-xl font-semibold tabular-nums">{tile.value}</span>
            </span>
          </>
        );
        return tile.onClick ? (
          <button
            key={tile.id}
            type="button"
            className={`${box} cursor-pointer hover:bg-accent`}
            onClick={tile.onClick}
          >
            {body}
          </button>
        ) : (
          <div key={tile.id} className={box}>{body}</div>
        );
      })}
    </div>
  );
}

export type Column<T> = {
  key: string;
  label: string;
  render: (row: T) => ReactNode;
  align?: 'right';
  /** The stored property shown, so a right-click answers where the value came from. */
  property?: string;
};

/** A table that fits its page. `onOpen` makes each row open; `first` rows show before "Show more". */
export function DataTable<T extends { id: string }>({
  rows,
  columns,
  onOpen,
  first = 50,
  empty = 'Nothing here yet',
}: {
  rows: T[];
  columns: Column<T>[];
  onOpen?: (row: T) => void;
  first?: number;
  empty?: string;
}) {
  const [shown, setShown] = useState(first);
  if (!rows.length) return <p className="py-10 text-center text-sm text-muted-foreground">{empty}</p>;
  return (
    <div className="overflow-hidden rounded-lg border border-border bg-card">
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-sm">
          <thead className="bg-muted text-xs text-muted-foreground">
            <tr>
              {columns.map((column) => (
                <th
                  key={column.key}
                  className={`px-3 py-2 font-medium ${column.align === 'right' ? 'text-right' : 'text-left'}`}
                >
                  {column.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, shown).map((row) => (
              <tr
                key={row.id}
                className={`border-t border-border ${onOpen ? 'cursor-pointer hover:bg-accent' : ''}`}
                onClick={onOpen ? () => onOpen(row) : undefined}
              >
                {columns.map((column, index) => (
                  <td
                    key={column.key}
                    className={`px-3 py-2.5 ${column.align === 'right' ? 'text-right tabular-nums' : ''}`}
                    {...(column.property ? lodgeRef(row.id, column.property) : {})}
                  >
                    {index === 0 && onOpen ? (
                      <button type="button" className="cursor-pointer text-left font-medium">
                        {column.render(row)}
                      </button>
                    ) : (
                      column.render(row)
                    )}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length > shown && (
        <button
          type="button"
          className="w-full cursor-pointer border-t border-border px-3 py-2 text-sm text-muted-foreground hover:bg-accent"
          onClick={() => setShown(shown + 100)}
        >
          Show more · {shown.toLocaleString()} of {rows.length.toLocaleString()}
        </button>
      )}
    </div>
  );
}

/** A record opened over the page: title on top, `footer` pinned below, only the body scrolls. */
export function Dialog({
  title,
  subtitle,
  icon,
  footer,
  onClose,
  children,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  icon?: ReactNode;
  footer?: ReactNode;
  onClose: () => void;
  children: ReactNode;
}) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  return (
    <div
      className="fixed inset-0 z-50 grid place-items-center p-4 backdrop-brightness-50"
      onClick={onClose}
    >
      <section
        role="dialog"
        aria-modal="true"
        aria-label={typeof title === 'string' ? title : undefined}
        className="flex max-h-[85vh] w-full max-w-2xl flex-col rounded-lg border border-border bg-background"
        onClick={(event) => event.stopPropagation()}
      >
        <header className="flex items-center gap-3 border-b border-border p-4">
          {icon}
          <div className="min-w-0 flex-1">
            <h2 className="truncate text-base font-semibold">{title}</h2>
            {subtitle && <p className="text-xs text-muted-foreground">{subtitle}</p>}
          </div>
          <Button aria-label="Close" onClick={onClose}><X size={16} /></Button>
        </header>
        <div className="min-h-32 flex-1 overflow-y-auto p-4">{children}</div>
        {footer && <footer className="flex justify-end gap-2 border-t border-border p-4">{footer}</footer>}
      </section>
    </div>
  );
}

export function Button({
  primary = false,
  className = '',
  ...props
}: { primary?: boolean } & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  const look = primary
    ? 'border-primary bg-primary text-primary-foreground hover:opacity-90'
    : 'border-border bg-background hover:bg-accent';
  return (
    <button
      type="button"
      className={`inline-flex h-8 cursor-pointer items-center justify-center gap-1.5 rounded-md border px-2.5 text-sm disabled:cursor-default disabled:opacity-50 ${look} ${className}`}
      {...props}
    />
  );
}

export function SearchBox({
  value,
  onChange,
  label,
}: {
  value: string;
  onChange: (value: string) => void;
  label: string;
}) {
  return (
    <label className="flex h-8 w-56 items-center gap-2 rounded-md border border-border bg-background px-2.5 text-muted-foreground">
      <Search size={15} aria-hidden />
      <input
        className="w-full min-w-0 bg-transparent text-sm text-foreground outline-none"
        aria-label={label}
        placeholder={label}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  );
}

/** What did not load, and a way to try again. */
export function LoadError({ what, error, onRetry }: { what: string; error: string; onRetry: () => void }) {
  return (
    <div role="alert" className="flex items-center justify-between gap-3 rounded-lg bg-destructive/10 px-4 py-3 text-sm">
      <span>Could not load {what}. {error}</span>
      <Button onClick={onRetry}>Try again</Button>
    </div>
  );
}

export const Loading = ({ what }: { what: string }) => (
  <p className="py-10 text-center text-sm text-muted-foreground">Loading {what}…</p>
);

/** Loads on mount and whenever `key` changes; an older answer never replaces a newer one. */
export function useLoad<T>(key: string, load: () => Promise<T>) {
  const [state, setState] = useState<{ key: string; data?: T; error?: string }>({ key });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let current = true;
    setState((before) => (before.key === key ? { ...before, error: undefined } : { key }));
    load().then(
      (data) => current && setState({ key, data }),
      (reason: unknown) => {
        if (!current) return;
        const error = reason instanceof Error ? reason.message : String(reason);
        setState((before) => ({ ...before, error }));
      },
    );
    return () => { current = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, attempt]);
  const own = state.key === key ? state : { key };
  return { data: own.data, error: own.error, reload: () => setAttempt((n) => n + 1) };
}
