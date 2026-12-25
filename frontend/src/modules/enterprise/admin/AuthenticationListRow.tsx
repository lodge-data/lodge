import { IconX } from "@tabler/icons-react";
import { useMemo, useState, type KeyboardEvent } from "react";
import { useI18n } from "@/lib/i18n";

function toStringList(value: string): string[] {
  return value
    .replace(/\n/g, ",")
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

export function EditableListRow({
  label,
  items,
  emptyLabel,
  onSave,
  saving,
  hint,
}: {
  label: string;
  items: string[];
  emptyLabel: string;
  onSave: (next: string[]) => void;
  saving: boolean;
  hint?: string;
}) {
  const serialized = useMemo(() => JSON.stringify(items), [items]);
  return (
    <EditableListDraft
      key={serialized}
      label={label}
      items={items}
      emptyLabel={emptyLabel}
      onSave={onSave}
      saving={saving}
      hint={hint}
      serialized={serialized}
    />
  );
}

function EditableListDraft({
  label,
  items,
  emptyLabel,
  onSave,
  saving,
  hint,
  serialized,
}: {
  label: string;
  items: string[];
  emptyLabel: string;
  onSave: (next: string[]) => void;
  saving: boolean;
  hint?: string;
  serialized: string;
}) {
  const { t: i18nT } = useI18n();
  const [draftItems, setDraftItems] = useState(items);
  const [entry, setEntry] = useState("");
  const draftSerialized = useMemo(
    () => JSON.stringify(draftItems),
    [draftItems],
  );
  const dirty = draftSerialized !== serialized;

  const addValues = (raw: string) => {
    const values = toStringList(raw);
    if (!values.length) return;
    setDraftItems((current) => {
      const next = [...current];
      for (const value of values) {
        if (!next.includes(value)) next.push(value);
      }
      return next;
    });
    setEntry("");
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Enter" || event.key === ",") {
      event.preventDefault();
      addValues(entry);
    }
    if (event.key === "Backspace" && !entry && draftItems.length) {
      setDraftItems((current) => current.slice(0, -1));
    }
  };

  return (
    <div className="flex flex-col gap-1 px-3 py-2">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <span className="text-xs text-foreground">{label}</span>
          {hint && (
            <p className="mt-0.5 text-caption text-muted-foreground/80">
              {hint}
            </p>
          )}
        </div>
        <div className="flex min-w-80 flex-1 flex-col items-stretch gap-1">
          <div className="flex min-h-8 flex-wrap items-center gap-1 rounded border border-border bg-background px-1.5 py-1">
            {draftItems.length === 0 && (
              <span className="px-1 text-xs text-muted-foreground/70">
                {emptyLabel}
              </span>
            )}
            {draftItems.map((item) => (
              <span
                key={item}
                className="inline-flex items-center gap-1 rounded bg-muted px-2 py-0.5 font-mono text-caption"
              >
                {item}
                <button
                  type="button"
                  onClick={() =>
                    setDraftItems((current) =>
                      current.filter((candidate) => candidate !== item),
                    )
                  }
                  className="text-muted-foreground hover:text-foreground"
                  aria-label={i18nT("Remove {value0}", { value0: item })}
                >
                  <IconX size={10} />
                </button>
              </span>
            ))}
            <input
              value={entry}
              onChange={(event) => setEntry(event.target.value)}
              onKeyDown={handleKeyDown}
              onPaste={(event) => {
                const pasted = event.clipboardData.getData("text");
                if (pasted.includes(",") || pasted.includes("\n")) {
                  event.preventDefault();
                  addValues(pasted);
                }
              }}
              onBlur={() => addValues(entry)}
              placeholder={
                draftItems.length ? i18nT("Add value") : i18nT("Type a value")
              }
              className="min-w-28 flex-1 bg-transparent px-1 py-0.5 text-xs outline-none"
            />
          </div>
          <div className="flex justify-end gap-1">
            <button
              onClick={() => {
                setDraftItems(items);
                setEntry("");
              }}
              disabled={!dirty || saving}
              className="rounded border border-border px-2 py-1 text-caption hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-50"
            >
              {i18nT("Reset")}
            </button>
            <button
              onClick={() => onSave(draftItems)}
              disabled={!dirty || saving}
              className="rounded border border-border px-2 py-1 text-caption hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-50"
            >
              {i18nT("Save")}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
