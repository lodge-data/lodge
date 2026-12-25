import { useI18n, getActiveLocale } from "@/lib/i18n";

// Snapshots are server-controlled `Record<string, unknown>` blobs;
// cap recursion so a deeply-nested payload can't blow the JS stack.
// Past the cap, fall back to a raw JSON view.
const SNAPSHOT_MAX_DEPTH = 5;

export function SnapshotView({
  snapshot,
}: {
  snapshot: Record<string, unknown>;
}) {
  const { t: i18nT } = useI18n();
  const entries = Object.entries(snapshot);
  if (entries.length === 0) {
    return (
      <div className="rounded-md border border-dashed bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
        {i18nT("Snapshot is empty.")}
      </div>
    );
  }
  return (
    <dl className="grid grid-cols-[minmax(140px,180px)_1fr] gap-x-3 gap-y-1.5 text-meta">
      {entries.map(([key, value]) => (
        <SnapshotRow key={key} field={key} value={value} depth={0} />
      ))}
    </dl>
  );
}

function SnapshotRow({
  field,
  value,
  depth,
}: {
  field: string;
  value: unknown;
  depth: number;
}) {
  return (
    <>
      <dt className="text-muted-foreground">{humanizeKey(field)}</dt>
      <dd className="min-w-0 text-foreground">
        <SnapshotValue value={value} depth={depth} />
      </dd>
    </>
  );
}

function SnapshotValue({ value, depth }: { value: unknown; depth: number }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  if (value === null || value === undefined) {
    return <span className="text-muted-foreground">—</span>;
  }
  if (typeof value === "boolean") {
    return <span>{value ? i18nT("Yes") : i18nT("No")}</span>;
  }
  if (typeof value === "number") {
    return (
      <span className="font-mono text-label">
        {value.toLocaleString(getActiveLocale())}
      </span>
    );
  }
  if (typeof value === "string") {
    if (value === "")
      return <span className="text-muted-foreground">{i18nT("(empty)")}</span>;
    if (value.length > 200) {
      return (
        <details className="group">
          <summary className="cursor-pointer select-none text-caption text-muted-foreground hover:text-foreground">
            {value.slice(0, 80)}…{" "}
            <span className="text-caption uppercase">{i18nT("show full")}</span>
          </summary>
          <div className="mt-1 whitespace-pre-wrap break-words rounded bg-muted/40 p-2 font-mono text-caption">
            {value}
          </div>
        </details>
      );
    }
    return <span className="break-words">{value}</span>;
  }
  if (Array.isArray(value)) {
    if (value.length === 0) {
      return (
        <span className="text-muted-foreground">{i18nT("[] (empty)")}</span>
      );
    }
    return (
      <details className="group">
        <summary className="cursor-pointer select-none text-caption text-muted-foreground hover:text-foreground">
          {value.length.toLocaleString(getActiveLocale())}{" "}
          {value.length === 1 ? i18nT("item") : i18nT("items")}{" "}
          <span className="text-caption uppercase">{i18nT("expand")}</span>
        </summary>
        <pre className="m-0 mt-1 max-h-[200px] overflow-auto rounded bg-muted/40 p-2 font-mono text-caption">
          {JSON.stringify(value, null, 2)}
        </pre>
      </details>
    );
  }
  if (typeof value === "object") {
    const obj = value as Record<string, unknown>;
    const keys = Object.keys(obj);
    if (keys.length === 0) {
      return (
        <span className="text-muted-foreground">
          {i18nRich("{value0} (empty)", { value0: "{}" })}
        </span>
      );
    }
    if (depth >= SNAPSHOT_MAX_DEPTH) {
      return (
        <details className="group">
          <summary className="cursor-pointer select-none text-caption text-muted-foreground hover:text-foreground">
            {keys.length === 1
              ? i18nT("1 field")
              : i18nT("{value0} fields", { value0: keys.length })}{" "}
            <span className="text-caption uppercase">{i18nT("show raw")}</span>
          </summary>
          <pre className="m-0 mt-1 max-h-[200px] overflow-auto rounded bg-muted/40 p-2 font-mono text-caption">
            {JSON.stringify(value, null, 2)}
          </pre>
        </details>
      );
    }
    return (
      <details className="group">
        <summary className="cursor-pointer select-none text-caption text-muted-foreground hover:text-foreground">
          {keys.length === 1
            ? i18nT("1 field")
            : i18nT("{value0} fields", { value0: keys.length })}{" "}
          <span className="text-caption uppercase">{i18nT("expand")}</span>
        </summary>
        <dl className="mt-1 grid grid-cols-[minmax(120px,160px)_1fr] gap-x-2 gap-y-1 rounded bg-muted/40 p-2 text-label">
          {keys.map((subKey) => (
            <SnapshotRow
              key={subKey}
              field={subKey}
              value={obj[subKey]}
              depth={depth + 1}
            />
          ))}
        </dl>
      </details>
    );
  }
  return <span className="font-mono text-label">{String(value)}</span>;
}

function humanizeKey(key: string): string {
  return key
    .replace(/[_-]+/g, " ")
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .replace(/\b\w/g, (char) => char.toUpperCase());
}
