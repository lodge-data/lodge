import { LocaleSelect } from "@/components/i18n/LocaleSelect";
import type { BrandingForm } from "./brandingTypes";
import { useI18n } from "@/lib/i18n";

interface BrandingSettingsSectionProps {
  form: BrandingForm;
  set: <K extends keyof BrandingForm>(key: K, value: BrandingForm[K]) => void;
}

export function BrandingSettingsSection({
  form,
  set,
}: BrandingSettingsSectionProps) {
  const { t: i18nT } = useI18n();
  return (
    <section>
      <h2 className="mb-3 text-xs font-semibold text-muted-foreground">
        {i18nT("Settings")}
      </h2>
      <div className="space-y-3">
        <div>
          <label className="mb-1 block text-sm font-medium">
            {i18nT("Support email")}
          </label>
          <input
            type="email"
            className="w-full rounded border border-border bg-background px-3 py-1.5 text-sm"
            placeholder={i18nT("support@example.com")}
            value={form.support_email ?? ""}
            onChange={(event) =>
              set("support_email", event.target.value || null)
            }
          />
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="mb-1 block text-sm font-medium">
              {i18nT("Default locale")}
            </label>
            <LocaleSelect
              className="w-full rounded border border-border bg-background px-2 py-1.5 text-sm"
              value={form.default_locale ?? "en"}
              onChange={(value) => set("default_locale", value)}
            />
          </div>
          <div>
            <label className="mb-1 block text-sm font-medium">
              {i18nT("Default theme")}
            </label>
            <select
              className="w-full rounded border border-border bg-background px-2 py-1.5 text-sm"
              value={form.default_theme ?? ""}
              onChange={(event) =>
                set("default_theme", event.target.value || null)
              }
            >
              <option value="">{i18nT("Follow OS preference")}</option>
              <option value="light">{i18nT("Light")}</option>
              <option value="dark">{i18nT("Dark")}</option>
            </select>
          </div>
        </div>
      </div>
    </section>
  );
}
