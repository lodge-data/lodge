import type React from "react";

import type { EditableSetting } from "./types";
import { useI18n } from "@/lib/i18n";

export function SettingInput({
  setting,
  id,
  describedBy,
  draft,
  setDraft,
  placeholder,
  onEnter,
  onEscape,
}: {
  setting: EditableSetting;
  id: string;
  describedBy?: string;
  draft: string;
  setDraft: (value: string) => void;
  placeholder?: string;
  onEnter: () => void;
  onEscape: () => void;
}) {
  const { t: i18nT } = useI18n();
  const common = {
    id,
    "aria-describedby": describedBy,
    value: draft,
    onChange: (
      event: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>,
    ) => setDraft(event.target.value),
    onKeyDown: (
      event: React.KeyboardEvent<HTMLInputElement | HTMLSelectElement>,
    ) => {
      if (event.key === "Enter") onEnter();
      if (event.key === "Escape") onEscape();
    },
    autoFocus: true,
    className:
      "flex-1 rounded border border-border bg-background px-2 py-1 text-xs outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50",
  };

  if (setting.type === "bool") {
    return (
      <select {...common}>
        <option value="true">{i18nT("Enabled")}</option>
        <option value="false">{i18nT("Disabled")}</option>
      </select>
    );
  }

  return (
    <input
      {...common}
      type={
        setting.secret
          ? "password"
          : setting.type === "int" || setting.type === "float"
            ? "number"
            : "text"
      }
      step={setting.type === "float" ? "0.01" : undefined}
      placeholder={
        setting.secret && setting.is_set
          ? i18nT("Enter replacement secret")
          : placeholder
      }
    />
  );
}

export function SettingValue({ setting }: { setting: EditableSetting }) {
  const { t: i18nT } = useI18n();
  if (setting.secret) {
    return setting.is_set ? (
      <span className="rounded bg-muted px-1.5 py-0.5 text-caption text-muted-foreground">
        {i18nT("configured")}
      </span>
    ) : (
      <span className="text-muted-foreground/60">{i18nT("not set")}</span>
    );
  }
  if (setting.type === "bool") {
    const enabled = setting.value === true;
    return (
      <span
        className={`rounded px-1.5 py-0.5 text-caption ${
          enabled
            ? "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
            : "bg-muted text-muted-foreground"
        }`}
      >
        {enabled ? i18nT("enabled") : i18nT("disabled")}
      </span>
    );
  }
  if (setting.value === null || setting.value === undefined) {
    return <span className="text-muted-foreground/60">—</span>;
  }
  return <span className="text-foreground">{String(setting.value)}</span>;
}

export function SystemValue({ value }: { value: unknown }) {
  const { t: i18nT } = useI18n();
  if (value === null || value === undefined || value === "") {
    return <span className="text-muted-foreground/60">—</span>;
  }
  if (typeof value === "boolean") {
    return (
      <span
        className={`rounded px-1.5 py-0.5 text-caption ${
          value
            ? "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
            : "bg-muted text-muted-foreground"
        }`}
      >
        {value ? i18nT("enabled") : i18nT("disabled")}
      </span>
    );
  }
  return <span className="font-mono text-foreground">{String(value)}</span>;
}
