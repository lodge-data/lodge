import { IconCheck, IconX } from "@tabler/icons-react";
import { useState, type ReactNode } from "react";
import { useI18n, defineSourceText } from "@/lib/i18n";

export interface EditableSetting {
  key: string;
  value: string | number | boolean | string[] | null;
  type: "str" | "int" | "float" | "bool" | "list";
  secret: boolean;
  is_set: boolean;
}

function boolLabel(value: boolean): string {
  return value ? defineSourceText("enabled") : defineSourceText("disabled");
}

export function Section({
  title,
  hint,
  children,
}: {
  title: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <div className="overflow-hidden rounded border border-border">
      <div className="border-b border-border bg-muted/30 px-3 py-2">
        <span className="text-xs font-medium text-foreground">{title}</span>
        {hint && (
          <p className="mt-0.5 text-caption text-muted-foreground">{hint}</p>
        )}
      </div>
      <div className="divide-y divide-border">{children}</div>
    </div>
  );
}

export function Row({
  label,
  value,
  hint,
}: {
  label: string;
  value: string;
  hint?: string;
}) {
  return (
    <div className="flex flex-col gap-0.5 px-3 py-2">
      <div className="flex items-baseline justify-between gap-3">
        <span className="text-xs text-muted-foreground">{label}</span>
        <span className="font-mono text-xs text-foreground">{value}</span>
      </div>
      {hint && <p className="text-caption text-muted-foreground/80">{hint}</p>}
    </div>
  );
}

export function BoolRow({
  label,
  value,
  hint,
}: {
  label: string;
  value: boolean;
  hint?: string;
}) {
  return (
    <div className="flex flex-col gap-0.5 px-3 py-2">
      <div className="flex items-baseline justify-between gap-3">
        <span className="text-xs text-muted-foreground">{label}</span>
        <span
          className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-caption uppercase ${
            value
              ? "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
              : "bg-muted text-muted-foreground"
          }`}
        >
          {value ? <IconCheck size={10} /> : <IconX size={10} />}
          {boolLabel(value)}
        </span>
      </div>
      {hint && <p className="text-caption text-muted-foreground/80">{hint}</p>}
    </div>
  );
}

export function BoolRowEditable({
  label,
  value,
  onChange,
  saving,
  hint,
}: {
  label: string;
  value: boolean;
  onChange: (next: boolean) => void;
  saving: boolean;
  hint?: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex flex-col gap-0.5 px-3 py-2">
      <div className="flex items-center justify-between gap-3">
        <span className="text-xs text-foreground">{label}</span>
        <button
          onClick={() => onChange(!value)}
          disabled={saving}
          className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-caption uppercase transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
            value
              ? "bg-emerald-500/10 text-emerald-600 hover:bg-emerald-500/20 dark:text-emerald-400"
              : "bg-muted text-muted-foreground hover:bg-surface-hover"
          }`}
          title={i18nT("Click to set {value0}", { value0: boolLabel(!value) })}
        >
          {value ? <IconCheck size={10} /> : <IconX size={10} />}
          {boolLabel(value)}
        </button>
      </div>
      {hint && <p className="text-caption text-muted-foreground/80">{hint}</p>}
    </div>
  );
}

export function IntRowEditable({
  label,
  value,
  onSave,
  saving,
  hint,
}: {
  label: string;
  value: number;
  onSave: (next: number) => void;
  saving: boolean;
  hint?: string;
}) {
  return (
    <IntRowDraft
      key={String(value)}
      label={label}
      value={value}
      onSave={onSave}
      saving={saving}
      hint={hint}
    />
  );
}

function IntRowDraft({
  label,
  value,
  onSave,
  saving,
  hint,
}: {
  label: string;
  value: number;
  onSave: (next: number) => void;
  saving: boolean;
  hint?: string;
}) {
  const { t: i18nT } = useI18n();
  const [draft, setDraft] = useState(String(value));
  const dirty = draft !== String(value);
  return (
    <div className="flex flex-col gap-0.5 px-3 py-2">
      <div className="flex items-center justify-between gap-3">
        <span className="text-xs text-foreground">{label}</span>
        <div className="flex items-center gap-1">
          <input
            type="number"
            min={0}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            className="w-20 rounded border border-border bg-background px-2 py-0.5 text-right text-xs"
          />
          <button
            onClick={() => {
              const parsed = parseInt(draft, 10);
              if (!Number.isNaN(parsed) && parsed >= 0) onSave(parsed);
            }}
            disabled={!dirty || saving}
            className="rounded border border-border px-2 py-0.5 text-caption hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-50"
          >
            {i18nT("Save")}
          </button>
        </div>
      </div>
      {hint && <p className="text-caption text-muted-foreground/80">{hint}</p>}
    </div>
  );
}

export function TextRowEditable({
  label,
  value,
  emptyValue = "",
  onSave,
  saving,
  hint,
  multiline,
}: {
  label: string;
  value: string;
  emptyValue?: string;
  onSave: (next: string) => void;
  saving: boolean;
  hint?: string;
  multiline?: boolean;
}) {
  return (
    <TextRowDraft
      key={value}
      label={label}
      value={value}
      emptyValue={emptyValue}
      onSave={onSave}
      saving={saving}
      hint={hint}
      multiline={multiline}
    />
  );
}

function TextRowDraft({
  label,
  value,
  emptyValue,
  onSave,
  saving,
  hint,
  multiline,
}: {
  label: string;
  value: string;
  emptyValue: string;
  onSave: (next: string) => void;
  saving: boolean;
  hint?: string;
  multiline?: boolean;
}) {
  const { t: i18nT } = useI18n();
  const [draft, setDraft] = useState(value);
  const dirty = draft !== value;
  const display = value || emptyValue;
  return (
    <div className="flex flex-col gap-1 px-3 py-2">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <span className="text-xs text-foreground">{label}</span>
          {!dirty && display && (
            <div className="mt-0.5 truncate font-mono text-caption text-muted-foreground">
              {display}
            </div>
          )}
        </div>
        <div className="flex min-w-64 flex-1 items-start justify-end gap-1">
          {multiline ? (
            <textarea
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              rows={4}
              className="min-h-20 w-full max-w-xl rounded border border-border bg-background px-2 py-1 text-xs"
            />
          ) : (
            <input
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              placeholder={emptyValue}
              className="w-full max-w-xl rounded border border-border bg-background px-2 py-1 text-xs"
            />
          )}
          <button
            onClick={() => onSave(draft.trim())}
            disabled={!dirty || saving}
            className="rounded border border-border px-2 py-1 text-caption hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-50"
          >
            {i18nT("Save")}
          </button>
        </div>
      </div>
      {hint && <p className="text-caption text-muted-foreground/80">{hint}</p>}
    </div>
  );
}

export function SecretRowEditable({
  label,
  setting,
  onSave,
  saving,
  hint,
  multiline,
}: {
  label: string;
  setting: EditableSetting | undefined;
  onSave: (next: string) => void;
  saving: boolean;
  hint?: string;
  multiline?: boolean;
}) {
  const { t: i18nT } = useI18n();
  const [draft, setDraft] = useState("");
  const hasSecret = Boolean(setting?.is_set);
  return (
    <div className="flex flex-col gap-1 px-3 py-2">
      <div className="flex items-start justify-between gap-3">
        <div>
          <span className="text-xs text-foreground">{label}</span>
          <div className="mt-0.5 text-caption text-muted-foreground">
            {hasSecret ? i18nT("Set") : i18nT("Not set")}
          </div>
        </div>
        <div className="flex min-w-64 flex-1 items-start justify-end gap-1">
          {multiline ? (
            <textarea
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              rows={4}
              placeholder={
                hasSecret ? i18nT("Paste replacement") : i18nT("Paste value")
              }
              className="min-h-20 w-full max-w-xl rounded border border-border bg-background px-2 py-1 text-xs"
            />
          ) : (
            <input
              type="password"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              placeholder={
                hasSecret ? i18nT("Paste replacement") : i18nT("Paste value")
              }
              className="w-full max-w-xl rounded border border-border bg-background px-2 py-1 text-xs"
            />
          )}
          <button
            onClick={() => {
              onSave(draft);
              setDraft("");
            }}
            disabled={!draft || saving}
            className="rounded border border-border px-2 py-1 text-caption hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-50"
          >
            {hasSecret ? i18nT("Replace") : i18nT("Set")}
          </button>
          {hasSecret && (
            <button
              onClick={() => {
                onSave("");
                setDraft("");
              }}
              disabled={saving}
              className="rounded border border-border px-2 py-1 text-caption text-destructive hover:bg-destructive/10 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {i18nT("Clear")}
            </button>
          )}
        </div>
      </div>
      {hint && <p className="text-caption text-muted-foreground/80">{hint}</p>}
    </div>
  );
}
