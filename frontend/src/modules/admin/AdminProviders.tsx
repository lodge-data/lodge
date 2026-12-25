import { toast } from "sonner";
import {
  IconAlertTriangle,
  IconCheck,
  IconKey,
  IconRefresh,
  IconX,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import type { ProviderInfo } from "@/api/types";
import { Separator } from "@/components/ui/separator";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface ConfigEntry {
  key: string;
  value: string | number | boolean | null;
  type: "str" | "int" | "float" | "bool";
  secret: boolean;
  is_set: boolean;
}

interface ConfigResponse {
  system: Record<string, unknown>;
  editable: ConfigEntry[];
}

interface ProviderRow {
  provider: ProviderInfo;
  apiKeyEntry: ConfigEntry | undefined;
  apiBaseEntry: ConfigEntry | undefined;
}

function settingKey(
  providerName: string,
  suffix: "api_key" | "api_base",
): string {
  return `provider_${providerName}_${suffix}`;
}

export function AdminProviders() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [editable, setEditable] = useState<ConfigEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);
  const [testResults, setTestResults] = useState<
    Record<string, { ok: boolean; detail?: string; model_count?: number }>
  >({});
  const [testing, setTesting] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [providerList, config] = await Promise.all([
        apiFetch<ProviderInfo[]>("/admin/providers"),
        apiFetch<ConfigResponse>("/admin/config"),
      ]);
      setProviders(providerList);
      setEditable(config.editable);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load providers"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const startEdit = (entry: ConfigEntry) => {
    setEditing(entry.key);
    if (entry.secret) {
      setDraft("");
    } else {
      setDraft(
        entry.value === null || entry.value === undefined
          ? ""
          : String(entry.value),
      );
    }
  };

  const cancelEdit = () => {
    setEditing(null);
    setDraft("");
  };

  const saveEdit = async (entry: ConfigEntry) => {
    if (entry.secret && draft.trim() === "") {
      toast.error(i18nT("Enter a new secret value before saving"));
      return;
    }
    setSaving(true);
    try {
      await apiFetch("/admin/config", {
        method: "PATCH",
        body: JSON.stringify({ key: entry.key, value: draft }),
      });
      setEditing(null);
      setDraft("");
      load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Update failed"));
    } finally {
      setSaving(false);
    }
  };

  const testProvider = async (providerName: string) => {
    setTesting(providerName);
    try {
      const result = await apiFetch<{
        ok: boolean;
        detail?: string;
        model_count?: number;
      }>(`/admin/providers/${providerName}/test`, { method: "POST" });
      setTestResults((prev) => ({ ...prev, [providerName]: result }));
    } catch (err) {
      setTestResults((prev) => ({
        ...prev,
        [providerName]: {
          ok: false,
          detail: err instanceof Error ? err.message : i18nT("Test failed"),
        },
      }));
    } finally {
      setTesting(null);
    }
  };

  const entryByKey = new Map(editable.map((e) => [e.key, e]));
  const rows: ProviderRow[] = providers.map((p) => ({
    provider: p,
    apiKeyEntry: entryByKey.get(settingKey(p.name, "api_key")),
    apiBaseEntry: entryByKey.get(settingKey(p.name, "api_base")),
  }));
  const anyEmbeddingProviderConfigured = providers.some(
    (provider) =>
      provider.configured &&
      // OpenAI-protocol providers reach the embedding client with their
      // own base; Azure serves embedding deployments the same way.
      (provider.name === "openai" ||
        provider.name === "google_ai_studio" ||
        provider.name === "azure_openai"),
  );

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconKey className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Providers")}
          </h1>
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="flex items-center gap-1 rounded border border-border px-2 py-1 text-xs hover:bg-surface-hover disabled:opacity-50"
        >
          <IconRefresh size={12} className={loading ? "animate-spin" : ""} />
          {i18nRich("Refresh")}
        </button>
      </div>
      <Separator />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      <div className="max-w-3xl space-y-3 overflow-y-auto p-4">
        <p className="text-caption text-muted-foreground">
          {i18nRich(
            "Configure LLM providers. API providers need credentials; ChatGPT uses the server user's existing Codex login from <tag0>{value0}</tag0>. Models from a provider only appear in System Config dropdowns once that provider is configured.",
            {
              value0: i18nT("~/.codex/auth.json"),
              tag0: (chunks) => <code>{chunks}</code>,
            },
          )}
        </p>
        {!anyEmbeddingProviderConfigured && (
          <div className="flex items-start gap-2 rounded border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
            <IconAlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>
              {i18nT(
                "AI chat can run from any configured model provider, but semantic document search needs an embedding-capable provider. Configure OpenAI or Google AI Studio to enable embeddings.",
              )}
            </span>
          </div>
        )}

        {rows.map(({ provider, apiKeyEntry, apiBaseEntry }) => {
          const result = testResults[provider.name];
          return (
            <div
              key={provider.name}
              className="rounded border border-border bg-card p-3"
            >
              <div className="mb-2 flex items-center justify-between gap-3">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-semibold text-foreground">
                    {provider.display_name}
                  </span>
                  {provider.configured ? (
                    <span className="rounded bg-emerald-500/10 px-1.5 py-0.5 text-[9px] uppercase tracking-wide text-emerald-500">
                      {i18nT("configured")}
                    </span>
                  ) : (
                    <span className="rounded bg-amber-500/10 px-1.5 py-0.5 text-[9px] uppercase tracking-wide text-amber-500">
                      {i18nT("needs credentials")}
                    </span>
                  )}
                </div>
                <button
                  onClick={() => testProvider(provider.name)}
                  disabled={
                    (!provider.configured &&
                      provider.client_type !== "chatgpt_codex") ||
                    testing === provider.name
                  }
                  className="rounded border border-border px-2 py-1 text-caption hover:bg-surface-hover disabled:opacity-50"
                >
                  {testing === provider.name
                    ? i18nT("Testing...")
                    : i18nT("Test")}
                </button>
              </div>

              {result && (
                <div
                  className={`mb-2 rounded border px-2 py-1 text-caption ${
                    result.ok
                      ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-500"
                      : "border-destructive/30 bg-destructive/10 text-destructive"
                  }`}
                >
                  {result.ok
                    ? i18nT("OK — {value0} models reported", {
                        value0: result.model_count ?? 0,
                      })
                    : i18nT("Failed — {detail}", {
                        detail: result.detail ?? i18nT("unknown error"),
                      })}
                </div>
              )}

              {provider.client_type === "chatgpt_codex" ? (
                <div className="rounded border border-border/70 bg-muted/30 px-2 py-2 text-caption text-muted-foreground">
                  {i18nRich(
                    "Run<tag0>{value0}</tag0> as the user running the Lodge API, then refresh this page. No API key is stored in Lodge.",
                    {
                      value0: i18nT("codex login"),
                      tag0: (chunks) => <code>{chunks}</code>,
                    },
                  )}
                </div>
              ) : (
                [apiKeyEntry, apiBaseEntry].map((entry) =>
                  entry ? (
                    <CredentialRow
                      key={entry.key}
                      entry={entry}
                      isEditing={editing === entry.key}
                      onStartEdit={() => startEdit(entry)}
                      onCancel={cancelEdit}
                      onSave={() => saveEdit(entry)}
                      draft={draft}
                      setDraft={setDraft}
                      saving={saving}
                    />
                  ) : null,
                )
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

interface CredentialRowProps {
  entry: ConfigEntry;
  isEditing: boolean;
  onStartEdit: () => void;
  onCancel: () => void;
  onSave: () => void;
  draft: string;
  setDraft: (v: string) => void;
  saving: boolean;
}

function CredentialRow({
  entry,
  isEditing,
  onStartEdit,
  onCancel,
  onSave,
  draft,
  setDraft,
  saving,
}: CredentialRowProps) {
  const { t: i18nT } = useI18n();
  // Robust against provider names that contain underscores (e.g. azure_openai).
  const fieldName = entry.key.endsWith("_api_key")
    ? "api key"
    : entry.key.endsWith("_api_base")
      ? "api base"
      : entry.key;
  return (
    <div className="flex items-center gap-2 py-1 text-xs">
      <span className="w-24 shrink-0 text-muted-foreground">{fieldName}</span>
      {isEditing ? (
        <div className="flex flex-1 items-center gap-1">
          <input
            type={entry.secret ? "password" : "text"}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") onSave();
              if (e.key === "Escape") onCancel();
            }}
            autoFocus
            placeholder={
              entry.secret && entry.is_set
                ? i18nT("Enter replacement secret")
                : undefined
            }
            className="flex-1 rounded border border-border bg-background px-2 py-1 text-xs outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50"
          />
          <button
            onClick={onSave}
            disabled={saving}
            className="rounded p-1 text-green-500 hover:bg-surface-hover disabled:opacity-50"
            title={i18nT("Save")}
          >
            <IconCheck size={12} />
          </button>
          <button
            onClick={onCancel}
            className="rounded p-1 text-muted-foreground hover:bg-surface-hover"
            title={i18nT("Cancel")}
          >
            <IconX size={12} />
          </button>
        </div>
      ) : (
        <button
          onClick={onStartEdit}
          className="flex-1 truncate rounded px-1 py-1 text-left text-foreground hover:bg-surface-hover"
        >
          {entry.secret ? (
            entry.is_set ? (
              <span className="rounded bg-muted px-1.5 py-0.5 text-caption text-muted-foreground">
                {i18nT("configured")}
              </span>
            ) : (
              <span className="text-muted-foreground/60">
                {i18nT("not set")}
              </span>
            )
          ) : entry.value ? (
            <span className="font-mono">{String(entry.value)}</span>
          ) : (
            <span className="text-muted-foreground/60">{i18nT("not set")}</span>
          )}
        </button>
      )}
    </div>
  );
}
