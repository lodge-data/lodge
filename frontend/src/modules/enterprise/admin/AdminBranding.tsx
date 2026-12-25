import {
  IconBrush,
  IconLoader2,
  IconRefresh,
  IconTrash,
  IconUpload,
  IconX,
} from "@tabler/icons-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { BrandingPreview } from "@/modules/admin/BrandingPreview";
import { BrandingSettingsSection } from "./BrandingSettingsSection";
import type { BrandingForm } from "./brandingTypes";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useAdminTenantTarget } from "@/hooks/useAdminTenantTarget";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

import type { LocalizedText } from "@/lib/i18n";

const EMPTY: BrandingForm = {
  display_name: null,
  logo_url: null,
  logo_content_type: null,
  primary_color: null,
  accent_color: null,
  background_color: null,
  foreground_color: null,
  card_color: null,
  muted_color: null,
  border_color: null,
  destructive_color: null,
  support_email: null,
  default_theme: null,
  default_locale: null,
};

const COLOR_FIELDS: {
  key: keyof BrandingForm;
  label: LocalizedText;
  hint: LocalizedText;
}[] = [
  {
    key: "primary_color",
    label: defineText("Primary"),
    hint: defineText("Buttons, links, active states"),
  },
  {
    key: "accent_color",
    label: defineText("Accent"),
    hint: defineText("Highlights and badges"),
  },
  {
    key: "background_color",
    label: defineText("Background"),
    hint: defineText("Page background"),
  },
  {
    key: "foreground_color",
    label: defineText("Foreground"),
    hint: defineText("Primary text"),
  },
  {
    key: "card_color",
    label: defineText("Card"),
    hint: defineText("Card and panel surfaces"),
  },
  {
    key: "muted_color",
    label: defineText("Muted"),
    hint: defineText("Subtle backgrounds"),
  },
  {
    key: "border_color",
    label: defineText("Border"),
    hint: defineText("Borders and dividers"),
  },
  {
    key: "destructive_color",
    label: defineText("Destructive"),
    hint: defineText("Error and danger states"),
  },
];

function ColorRow({
  label,
  hint,
  value,
  onChange,
  onClear,
}: {
  label: string;
  hint: string;
  value: string | null;
  onChange: (v: string) => void;
  onClear: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex items-center gap-3 py-2 border-b border-border last:border-0">
      <div className="w-28 shrink-0">
        <div className="text-sm font-medium">{label}</div>
        <div className="text-xs text-muted-foreground">{hint}</div>
      </div>
      <div className="flex items-center gap-2 flex-1">
        <input
          type="color"
          className="h-9 w-10 cursor-pointer rounded border border-border bg-background p-0.5"
          value={value ?? "#000000"}
          onChange={(e) => onChange(e.target.value)}
        />
        <input
          className="w-28 rounded border border-border bg-background px-2 py-1 font-mono text-sm"
          placeholder="#000000"
          value={value ?? ""}
          onChange={(e) => onChange(e.target.value)}
        />
        {value && (
          <button
            onClick={onClear}
            className="text-muted-foreground hover:text-foreground"
            title={i18nT("Clear (use theme default)")}
          >
            <IconX size={14} />
          </button>
        )}
        {!value && (
          <span className="text-xs text-muted-foreground italic">
            {i18nT("theme default")}
          </span>
        )}
      </div>
      {value && (
        <div
          className="h-7 w-7 shrink-0 rounded border border-border shadow-sm"
          style={{ background: value }}
        />
      )}
    </div>
  );
}

export function AdminBranding() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedTenantId = searchParams.get("tenant_id");
  const {
    tenants,
    tenantId,
    setTenantId,
    error: tenantsError,
  } = useAdminTenantTarget(requestedTenantId);
  // Reading takes tenant.settings.read (the route rule); saving and the logo
  // upload/delete take tenant.settings.write.
  const { can, systemAdmin } = useAdminCan();
  const canWrite = systemAdmin || can("tenant.settings.write");
  const [form, setForm] = useState<BrandingForm>(EMPTY);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [dragOver, setDragOver] = useState(false);
  const [logoKey, setLogoKey] = useState(() => Date.now());

  const load = useCallback(async () => {
    if (!tenantId) return;
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<BrandingForm>("/admin/tenant/branding", {
        headers: { "X-Tenant-Id": tenantId },
      });
      setForm({ ...EMPTY, ...data });
    } catch (e: unknown) {
      setError(
        e instanceof Error
          ? e.message
          : defineSourceText("Failed to load branding"),
      );
    } finally {
      setLoading(false);
    }
  }, [tenantId]);

  useEffect(() => {
    if (tenantId) load();
  }, [tenantId, load]);

  function set<K extends keyof BrandingForm>(key: K, value: BrandingForm[K]) {
    setForm((f) => ({ ...f, [key]: value }));
  }

  function setColor(key: keyof BrandingForm, value: string) {
    setForm((f) => ({ ...f, [key]: value.trim() || null }));
  }

  async function handleSave() {
    if (!tenantId) return;
    setSaving(true);
    try {
      await apiFetch("/admin/tenant/branding", {
        method: "PUT",
        headers: { "X-Tenant-Id": tenantId },
        body: JSON.stringify(form),
      });
      toast.success(i18nT("Branding saved"));
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Failed to save"));
    } finally {
      setSaving(false);
    }
  }

  async function uploadLogo(file: File) {
    if (!tenantId) return;
    const allowed = [
      "image/png",
      "image/jpeg",
      "image/webp",
      "image/svg+xml",
      "image/gif",
    ];
    if (!allowed.includes(file.type)) {
      toast.error(
        i18nT("Unsupported file type. Use PNG, JPEG, WebP, SVG, or GIF."),
      );
      return;
    }
    if (file.size > 5 * 1024 * 1024) {
      toast.error(i18nT("File exceeds 5 MB limit."));
      return;
    }
    setUploading(true);
    try {
      const formData = new FormData();
      formData.append("file", file);
      const res = await fetch("/api/admin/tenant/branding/logo", {
        method: "POST",
        credentials: "include",
        headers: { "X-Tenant-Id": tenantId },
        body: formData,
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: res.statusText }));
        throw new Error(err.detail ?? res.statusText);
      }
      const data = (await res.json()) as { url: string; content_type: string };
      setLogoKey(Date.now());
      setForm((f) => ({
        ...f,
        logo_url: null,
        logo_content_type: data.content_type,
      }));
      toast.success(i18nT("Logo uploaded"));
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Upload failed"));
    } finally {
      setUploading(false);
    }
  }

  async function handleDeleteLogo() {
    if (!tenantId) return;
    try {
      await apiFetch("/admin/tenant/branding/logo", {
        method: "DELETE",
        headers: { "X-Tenant-Id": tenantId },
      });
      setForm((f) => ({ ...f, logo_content_type: null }));
      toast.success(i18nT("Logo removed"));
    } catch (e: unknown) {
      toast.error(
        e instanceof Error ? e.message : i18nT("Failed to remove logo"),
      );
    }
  }

  const hasUploadedLogo = !!form.logo_content_type;
  const logoPreviewSrc = form.logo_url
    ? form.logo_url
    : hasUploadedLogo
      ? `/api/branding/logo/${tenantId}?t=${logoKey}`
      : null;

  return (
    <div className="flex h-full flex-col">
      {/* Header */}
      <div className="flex items-center gap-2 px-3 py-2">
        <IconBrush size={18} className="text-muted-foreground" />
        <h1 className="text-lg font-semibold">{i18nT("Branding")}</h1>
        {tenants.length > 1 && (
          <select
            className="ml-1 rounded border border-border bg-background px-2 py-1 text-sm"
            value={tenantId}
            onChange={(e) => {
              const nextTenantId = e.target.value;
              setTenantId(nextTenantId);
              setSearchParams({ tenant_id: nextTenantId });
            }}
          >
            {tenants.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
        )}
        <div className="ml-auto flex items-center gap-2">
          <Button variant="ghost" size="sm" onClick={load} disabled={loading}>
            <IconRefresh size={14} className={loading ? "animate-spin" : ""} />
          </Button>
          {canWrite && (
            <Button
              size="sm"
              onClick={handleSave}
              disabled={saving || !tenantId}
            >
              {saving ? (
                <IconLoader2 size={14} className="animate-spin" />
              ) : null}{" "}
              {i18nT("{value0} Save", { value0: " " })}
            </Button>
          )}
        </div>
      </div>
      <Separator />

      {(error ?? tenantsError) && (
        <p className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error ?? tenantsError}
        </p>
      )}

      {!tenantId ? (
        <p className="m-4 text-sm text-muted-foreground">
          {i18nT(
            "No tenants found. Create a tenant first via the Tenants page.",
          )}
        </p>
      ) : loading ? (
        <div className="flex items-center gap-2 m-4 text-sm text-muted-foreground">
          <IconLoader2 size={14} className="animate-spin" />{" "}
          {i18nRich("Loading…")}
        </div>
      ) : (
        <div className="flex flex-1 overflow-hidden">
          {/* Left: form */}
          <fieldset
            disabled={!canWrite}
            className="flex-1 overflow-y-auto p-4 space-y-6 min-w-0"
          >
            {/* Identity */}
            <section>
              <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground mb-3">
                {i18nT("Identity")}
              </h2>
              <div className="space-y-3">
                <div>
                  <label className="mb-1 block text-sm font-medium">
                    {i18nT("Organization name")}
                  </label>
                  <input
                    className="w-full rounded border border-border bg-background px-3 py-1.5 text-sm"
                    placeholder={i18nT("Acme Research Institute")}
                    value={form.display_name ?? ""}
                    onChange={(e) =>
                      set("display_name", e.target.value || null)
                    }
                  />
                  <p className="mt-1 text-xs text-muted-foreground">
                    {i18nT("Shown on the login page, browser tab, and emails.")}
                  </p>
                </div>

                {/* Logo */}
                <div>
                  <label className="mb-1 block text-sm font-medium">
                    {i18nT("Logo")}
                  </label>
                  <div className="space-y-2">
                    {/* Upload zone */}
                    <div
                      className={`relative flex flex-col items-center justify-center rounded-lg border-2 border-dashed p-6 transition-colors cursor-pointer ${
                        dragOver
                          ? "selection-glass"
                          : "border-border hover:border-selection-border hover:bg-surface-hover"
                      }`}
                      onDragOver={(e) => {
                        e.preventDefault();
                        setDragOver(true);
                      }}
                      onDragLeave={() => setDragOver(false)}
                      onDrop={(e) => {
                        e.preventDefault();
                        setDragOver(false);
                        const file = e.dataTransfer.files[0];
                        if (file && canWrite) uploadLogo(file);
                      }}
                      onClick={() => {
                        if (canWrite) fileInputRef.current?.click();
                      }}
                    >
                      {uploading ? (
                        <IconLoader2
                          size={20}
                          className="animate-spin text-muted-foreground mb-2"
                        />
                      ) : logoPreviewSrc ? (
                        <img
                          src={logoPreviewSrc}
                          alt={i18nT("Logo preview")}
                          className="mb-2 h-16 w-auto max-w-full object-contain"
                          onError={(e) => {
                            (e.target as HTMLImageElement).style.display =
                              "none";
                          }}
                        />
                      ) : (
                        <IconUpload
                          size={20}
                          className="text-muted-foreground mb-2"
                        />
                      )}
                      <p className="text-sm text-muted-foreground text-center">
                        {logoPreviewSrc
                          ? i18nT("Click or drag to replace")
                          : i18nT("Click to upload or drag and drop")}
                      </p>
                      <p className="text-xs text-muted-foreground mt-0.5">
                        {i18nT("PNG, JPEG, WebP, SVG, GIF · max 5 MB")}
                      </p>
                    </div>
                    <input
                      ref={fileInputRef}
                      type="file"
                      className="hidden"
                      accept="image/png,image/jpeg,image/webp,image/svg+xml,image/gif"
                      onChange={(e) => {
                        const file = e.target.files?.[0];
                        if (file) uploadLogo(file);
                        e.target.value = "";
                      }}
                    />

                    {/* Action buttons under upload zone */}
                    {(hasUploadedLogo || form.logo_url) && (
                      <div className="flex gap-2">
                        {hasUploadedLogo && (
                          <Button
                            variant="ghost"
                            size="sm"
                            className="text-destructive hover:text-destructive text-xs"
                            onClick={handleDeleteLogo}
                          >
                            <IconTrash size={12} />
                            {i18nRich("Remove uploaded logo")}
                          </Button>
                        )}
                      </div>
                    )}

                    {/* External URL fallback */}
                    <div>
                      <label className="mb-1 block text-xs text-muted-foreground">
                        {i18nT("Or use an external URL (CDN / brand portal)")}
                      </label>
                      <input
                        className="w-full rounded border border-border bg-background px-2 py-1.5 text-sm"
                        placeholder="https://cdn.example.com/logo.png"
                        value={form.logo_url ?? ""}
                        onChange={(e) =>
                          set("logo_url", e.target.value || null)
                        }
                      />
                    </div>
                  </div>
                </div>
              </div>
            </section>

            {/* Colors */}
            <section>
              <h2 className="text-xs font-semibold text-muted-foreground mb-1">
                {i18nT("Colors")}
              </h2>
              <p className="text-xs text-muted-foreground mb-3">
                {i18nT(
                  "All fields optional — leave blank to use the theme default. Changes apply site-wide.",
                )}
              </p>
              <div className="rounded-lg border border-border">
                {COLOR_FIELDS.map(({ key, label, hint }) => (
                  <ColorRow
                    key={key}
                    label={i18nT(label)}
                    hint={i18nT(hint)}
                    value={form[key] as string | null}
                    onChange={(v) => setColor(key, v)}
                    onClear={() => set(key, null)}
                  />
                ))}
              </div>
            </section>

            <BrandingSettingsSection form={form} set={set} />

            {canWrite && (
              <Button
                onClick={handleSave}
                disabled={saving || !tenantId}
                className="w-full"
              >
                {saving ? (
                  <IconLoader2 size={14} className="animate-spin" />
                ) : null}{" "}
                {i18nRich("Save branding")}
              </Button>
            )}
          </fieldset>

          {/* Right: live preview */}
          <div className="w-96 shrink-0 overflow-y-auto border-l border-border bg-muted/20 p-4">
            <h2 className="text-xs font-semibold text-muted-foreground mb-3">
              {i18nT("Live preview")}
            </h2>
            <BrandingPreview form={form} logoSrc={logoPreviewSrc} />
            <p className="mt-2 text-xs text-muted-foreground text-center">
              {i18nT("Updates as you edit. Save to apply site-wide.")}
            </p>
          </div>
        </div>
      )}
    </div>
  );
}
