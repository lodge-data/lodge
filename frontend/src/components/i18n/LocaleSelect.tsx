import type { ChangeEvent } from "react";
import { coreMessages, useI18n } from "@/lib/i18n";

interface LocaleSelectProps {
  value: string;
  onChange: (value: string) => void;
  className?: string;
  disabled?: boolean;
  includeOrganizationDefault?: boolean;
}

export function LocaleSelect({
  value,
  onChange,
  className,
  disabled = false,
  includeOrganizationDefault = false,
}: LocaleSelectProps) {
  const { availableLocales, t } = useI18n();

  function handleChange(event: ChangeEvent<HTMLSelectElement>) {
    onChange(event.target.value);
  }

  return (
    <select
      aria-label={t(coreMessages.language)}
      className={className}
      disabled={disabled || availableLocales.length === 0}
      value={value}
      onChange={handleChange}
    >
      {includeOrganizationDefault ? (
        <option value="">{t(coreMessages.useOrganizationLanguage)}</option>
      ) : null}
      {availableLocales.map((entry) => (
        <option key={entry.code} value={entry.code}>
          {entry.native_name} ({entry.code})
        </option>
      ))}
    </select>
  );
}
