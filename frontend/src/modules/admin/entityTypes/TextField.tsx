import { useId } from "react";
import { useI18n } from "@/lib/i18n";

export function TextField({
  label,
  value,
  onChange,
  placeholder,
  className,
  disabled = false,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  className?: string;
  disabled?: boolean;
}) {
  return (
    <label className={className}>
      <div className="mb-1 text-caption font-medium text-muted-foreground">
        {label}
      </div>
      <input
        className="w-full rounded border border-border bg-background px-2 py-1 text-sm"
        placeholder={placeholder}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  );
}

export function ColorField({
  label,
  value,
  onChange,
  placeholder,
  className,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  className?: string;
}) {
  const { t: i18nT } = useI18n();
  const textValue = value.trim();
  const pickerValue = normalizePickerColor(textValue) ?? "#64748b";
  const inputId = useId();
  return (
    <div className={className}>
      <div className="mb-1 flex items-center justify-between gap-2">
        <label
          htmlFor={inputId}
          className="text-caption font-medium text-muted-foreground"
        >
          {label}
        </label>
        {textValue ? (
          <button
            type="button"
            className="text-caption text-muted-foreground hover:text-foreground"
            onClick={() => onChange("")}
          >
            {i18nT("Clear")}
          </button>
        ) : null}
      </div>
      <div className="grid grid-cols-[2rem_minmax(0,1fr)] items-center gap-1.5">
        <input
          id={inputId}
          type="color"
          className="h-8 w-8 cursor-pointer rounded border border-border bg-background p-0.5"
          aria-label={i18nT("{value0} picker", { value0: label })}
          value={pickerValue}
          onChange={(event) => onChange(event.target.value)}
        />
        <input
          className="w-full min-w-0 flex-1 rounded border border-border bg-background px-2 py-1 text-sm"
          placeholder={placeholder ?? i18nT("#64748b")}
          value={value}
          aria-label={i18nT("{value0} hex value", { value0: label })}
          onChange={(event) => onChange(event.target.value)}
        />
      </div>
    </div>
  );
}

function normalizePickerColor(value: string): string | null {
  const trimmed = value.trim();
  return /^#[0-9a-fA-F]{6}$/.test(trimmed) ? trimmed : null;
}
