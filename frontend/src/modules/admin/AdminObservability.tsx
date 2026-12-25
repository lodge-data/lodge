import {
  IconAlertTriangle,
  IconCheck,
  IconDeviceFloppy,
  IconExternalLink,
  IconRefresh,
  IconTelescope,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface TracesStatus {
  otel_enabled: boolean;
  otel_endpoint: string;
  service_name: string;
  sample_ratio: number;
  capture_sql_statement: boolean;
  resource_attributes: string;
  trace_viewer_url: string;
  actively_shipping: boolean;
}

interface ObservabilityForm {
  enabled: boolean;
  endpoint: string;
  serviceName: string;
  sampleRatio: string;
  captureSql: boolean;
  resourceAttributes: string;
  traceViewerUrl: string;
}

function formFromStatus(status: TracesStatus): ObservabilityForm {
  return {
    enabled: status.otel_enabled,
    endpoint: status.otel_endpoint,
    serviceName: status.service_name || "lodge-api",
    sampleRatio: String(status.sample_ratio ?? 1),
    captureSql: status.capture_sql_statement,
    resourceAttributes: status.resource_attributes,
    traceViewerUrl: status.trace_viewer_url,
  };
}

function isHttpUrl(value: string): boolean {
  if (!value.trim()) return true;
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:";
  } catch {
    return false;
  }
}

function StatusPill({ ok, label }: { ok: boolean; label: string }) {
  const Icon = ok ? IconCheck : IconAlertTriangle;
  const cls = ok
    ? "bg-emerald-600/15 text-emerald-700 dark:text-emerald-300"
    : "bg-amber-600/15 text-amber-700 dark:text-amber-300";
  return (
    <span
      className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs font-medium ${cls}`}
    >
      <Icon size={12} />
      {label}
    </span>
  );
}

function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <label className="grid gap-1 text-xs">
      <span className="font-medium text-foreground">{label}</span>
      {children}
      {hint && <span className="text-muted-foreground">{hint}</span>}
    </label>
  );
}

function AdvancedRow({
  label,
  value,
}: {
  label: string;
  value: string | number | boolean;
}) {
  const display = value === "" ? "-" : String(value);
  return (
    <div className="grid gap-1 border-b border-border/50 py-2 text-xs sm:grid-cols-[180px_1fr]">
      <div className="text-muted-foreground">{label}</div>
      <div className="break-all font-mono text-foreground">{display}</div>
    </div>
  );
}

export function AdminObservability() {
  const { t: i18nT } = useI18n();
  const [status, setStatus] = useState<TracesStatus | null>(null);
  const [form, setForm] = useState<ObservabilityForm | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<TracesStatus>("/admin/observability/traces");
      setStatus(data);
      setForm(formFromStatus(data));
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load observability status"),
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const answer = useMemo(() => {
    if (!status) return null;
    if (status.actively_shipping) {
      return {
        title: i18nT("Tracing is configured"),
        body: defineSourceText("Lodge is set to send distributed traces to a collector. Open your trace viewer to inspect spans."),
        ok: true,
      };
    }
    if (status.otel_enabled) {
      return {
        title: i18nT("Tracing needs a collector"),
        body: defineSourceText("Tracing is enabled, but no collector endpoint is saved. Add the OTLP endpoint before relying on traces."),
        ok: false,
      };
    }
    return {
      title: i18nT("Tracing is off"),
      body: defineSourceText("Enable tracing here when you have an OpenTelemetry collector ready. Saved changes apply consistently after API and worker restart."),
      ok: false,
    };
  }, [i18nT, status]);

  const viewerSafe = status?.trace_viewer_url
    ? isHttpUrl(status.trace_viewer_url)
    : false;

  async function patchSetting(key: string, value: string | number | boolean) {
    await apiFetch("/admin/config", {
      method: "PATCH",
      body: JSON.stringify({ key, value }),
    });
  }

  async function save() {
    if (!form) return;
    const sampleRatio = Number.parseFloat(form.sampleRatio);
    if (Number.isNaN(sampleRatio) || sampleRatio < 0 || sampleRatio > 1) {
      setError(defineSourceText("Sample ratio must be a number between 0 and 1."));
      return;
    }
    if (!isHttpUrl(form.traceViewerUrl)) {
      setError(defineSourceText("Trace viewer URL must start with http:// or https://."));
      return;
    }
    setSaving(true);
    setError(null);
    setMessage(null);
    try {
      await patchSetting("otel_enabled", form.enabled);
      await patchSetting("otel_endpoint", form.endpoint.trim());
      await patchSetting(
        "otel_service_name",
        form.serviceName.trim() || "lodge-api",
      );
      await patchSetting("otel_sample_ratio", sampleRatio);
      await patchSetting("otel_capture_sql_statement", form.captureSql);
      await patchSetting(
        "otel_resource_attributes",
        form.resourceAttributes.trim(),
      );
      await patchSetting("otel_trace_viewer_url", form.traceViewerUrl.trim());
      setMessage(
        defineSourceText("Observability configuration saved. Restart API and workers so every process uses the same tracing settings."),
      );
      await load();
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to save observability configuration"),
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconTelescope className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Observability")}
          </h1>
        </div>
        <Button
          onClick={load}
          disabled={loading || saving}
          variant="outline"
          size="sm"
        >
          <IconRefresh size={14} className={loading ? "animate-spin" : ""} />
          {i18nT("Refresh")}
        </Button>
      </div>
      <Separator />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}
      {message && (
        <div className="m-3 rounded border border-emerald-600/30 bg-emerald-600/10 px-3 py-2 text-xs text-emerald-700 dark:text-emerald-300">
          {message}
        </div>
      )}

      <div className="flex-1 overflow-y-auto p-3">
        {!status || !form || !answer ? (
          <div className="rounded border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
            {loading
              ? i18nT("Loading...")
              : i18nT("No observability status available")}
          </div>
        ) : (
          <div className="space-y-4">
            <section className="rounded border border-border bg-card p-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="max-w-2xl">
                  <div className="text-xs font-semibold text-muted-foreground">
                    {i18nT("Trace answer")}
                  </div>
                  <h2 className="mt-1 text-xl font-semibold text-foreground">
                    {answer.title}
                  </h2>
                  <p className="mt-1 text-sm text-muted-foreground">
                    {answer.body}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <StatusPill
                    ok={answer.ok}
                    label={
                      status.actively_shipping ? defineSourceText("Shipping") : defineSourceText("Not shipping")
                    }
                  />
                  <StatusPill
                    ok={status.otel_enabled}
                    label={status.otel_enabled ? defineSourceText("Enabled") : defineSourceText("Disabled")}
                  />
                  {viewerSafe && (
                    <Button asChild size="sm" variant="outline">
                      <a
                        href={status.trace_viewer_url}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        <IconExternalLink size={14} />
                        {i18nT("Open viewer")}
                      </a>
                    </Button>
                  )}
                </div>
              </div>
            </section>

            <section className="rounded border border-border bg-card p-4">
              <div className="mb-3 flex items-center justify-between gap-3">
                <div>
                  <h3 className="text-sm font-semibold text-foreground">
                    {i18nT("Trace setup")}
                  </h3>
                  <p className="text-xs text-muted-foreground">
                    {i18nT(
                      "Configure where Lodge sends traces and where admins click to inspect them.",
                    )}
                  </p>
                </div>
                <Button onClick={save} disabled={saving || loading} size="sm">
                  <IconDeviceFloppy size={14} />
                  {saving ? i18nT("Saving...") : i18nT("Save")}
                </Button>
              </div>

              <div className="grid gap-3 lg:grid-cols-2">
                <label className="flex items-start gap-2 rounded border border-border p-3 text-xs">
                  <input
                    type="checkbox"
                    checked={form.enabled}
                    onChange={(event) =>
                      setForm({ ...form, enabled: event.target.checked })
                    }
                    className="mt-0.5"
                  />
                  <span>
                    <span className="block font-medium text-foreground">
                      {i18nT("Enable distributed tracing")}
                    </span>
                    <span className="text-muted-foreground">
                      {i18nT(
                        "Turn this on after the collector endpoint is ready.",
                      )}
                    </span>
                  </span>
                </label>
                <label className="flex items-start gap-2 rounded border border-border p-3 text-xs">
                  <input
                    type="checkbox"
                    checked={form.captureSql}
                    onChange={(event) =>
                      setForm({ ...form, captureSql: event.target.checked })
                    }
                    className="mt-0.5"
                  />
                  <span>
                    <span className="block font-medium text-foreground">
                      {i18nT("Capture SQL text")}
                    </span>
                    <span className="text-muted-foreground">
                      {i18nT(
                        "Only use with an approved trace backend because queries may include sensitive values.",
                      )}
                    </span>
                  </span>
                </label>

                <Field
                  label={defineSourceText("Collector endpoint")}
                  hint={defineSourceText("OTLP receiver URL, for example http://otel-collector:4318.")}
                >
                  <Input
                    value={form.endpoint}
                    onChange={(event) =>
                      setForm({ ...form, endpoint: event.target.value })
                    }
                    placeholder="http://otel-collector:4318"
                  />
                </Field>
                <Field
                  label={defineSourceText("Trace viewer")}
                  hint={defineSourceText("External Jaeger, Tempo, Honeycomb, or Lightstep URL.")}
                >
                  <Input
                    value={form.traceViewerUrl}
                    onChange={(event) =>
                      setForm({ ...form, traceViewerUrl: event.target.value })
                    }
                    placeholder="https://traces.example.com"
                  />
                </Field>
                <Field label={defineSourceText("Service name")}>
                  <Input
                    value={form.serviceName}
                    onChange={(event) =>
                      setForm({ ...form, serviceName: event.target.value })
                    }
                  />
                </Field>
                <Field
                  label={defineSourceText("Sample ratio")}
                  hint={defineSourceText("0 captures none, 1 captures all sampled spans.")}
                >
                  <Input
                    type="number"
                    min="0"
                    max="1"
                    step="0.01"
                    value={form.sampleRatio}
                    onChange={(event) =>
                      setForm({ ...form, sampleRatio: event.target.value })
                    }
                  />
                </Field>
                <Field
                  label={defineSourceText("Resource tags")}
                  hint={defineSourceText("Comma-separated tags such as deployment.environment=prod,cloud.region=us-east-2.")}
                >
                  <Input
                    value={form.resourceAttributes}
                    onChange={(event) =>
                      setForm({
                        ...form,
                        resourceAttributes: event.target.value,
                      })
                    }
                    placeholder={i18nT(
                      "deployment.environment=prod,cloud.region=us-east-2",
                    )}
                  />
                </Field>
              </div>

              {form.captureSql && (
                <div className="mt-3 rounded border border-amber-600/30 bg-amber-600/10 p-3 text-xs text-amber-700 dark:text-amber-300">
                  {i18nT(
                    "SQL text capture can send query contents to your trace backend. Keep it off unless that backend is approved for sensitive data.",
                  )}
                </div>
              )}
            </section>

            <details className="rounded border border-border bg-card p-3 text-xs">
              <summary className="cursor-pointer font-medium text-foreground">
                {i18nT("Advanced runtime details")}
              </summary>
              <div className="mt-2">
                <AdvancedRow label={defineSourceText("Service name")} value={status.service_name} />
                <AdvancedRow
                  label={defineSourceText("Collector endpoint")}
                  value={status.otel_endpoint}
                />
                <AdvancedRow label={defineSourceText("Sample ratio")} value={status.sample_ratio} />
                <AdvancedRow
                  label={defineSourceText("Capture SQL text")}
                  value={status.capture_sql_statement}
                />
                <AdvancedRow
                  label={defineSourceText("Resource tags")}
                  value={status.resource_attributes}
                />
                <AdvancedRow
                  label={defineSourceText("Trace viewer")}
                  value={status.trace_viewer_url}
                />
              </div>
            </details>
          </div>
        )}
      </div>
    </div>
  );
}
