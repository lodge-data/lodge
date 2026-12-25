import {
  IconAlertTriangle,
  IconCheck,
  IconRefresh,
  IconSettings,
  IconX,
} from "@tabler/icons-react";
import { toast } from "sonner";
import { useCallback, useEffect, useState } from "react";

import { apiFetch } from "@/api/client";
import type { LLMModel } from "@/api/types";
import {
  type SettingsTab,
  TabbedSettings,
} from "@/components/admin/TabbedSettings";
import { Separator } from "@/components/ui/separator";

import {
  SettingInput,
  SettingValue,
  SystemValue,
} from "./systemConfig/SystemConfigFields";
import { ResourceSettings } from "./systemConfig/ResourceSettings";
import { KEY_INFO } from "./systemConfig/settingInfo";
import { MODEL_DROPDOWN_KEYS, SECTIONS } from "./systemConfig/sections";
import type { ConfigResponse, EditableSetting } from "./systemConfig/types";
import { defineSourceText, sourceText, useI18n } from "@/lib/i18n";

export function SystemConfig() {
  const { t: i18nT } = useI18n();
  const [config, setConfig] = useState<ConfigResponse | null>(null);
  const [models, setModels] = useState<LLMModel[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState<string>("");
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [configData, modelData] = await Promise.all([
        apiFetch<ConfigResponse>("/admin/config"),
        apiFetch<LLMModel[]>("/admin/models?only_available=true"),
      ]);
      setConfig(configData);
      setModels(modelData);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load config"),
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const startEdit = (setting: EditableSetting) => {
    setEditing(setting.key);
    if (setting.secret) {
      // Always start blank for secrets so we don't echo masked value
      setDraft("");
    } else if (setting.value === null || setting.value === undefined) {
      setDraft("");
    } else {
      setDraft(String(setting.value));
    }
  };

  const cancelEdit = () => {
    setEditing(null);
    setDraft("");
  };

  const saveEdit = async (setting: EditableSetting) => {
    if (setting.secret && draft.trim() === "") {
      toast.error(i18nT("Enter a new secret value before saving"));
      return;
    }
    setSaving(true);
    let parsed: string | number | boolean | null = draft;
    try {
      if (setting.key === "default_max_storage_gb" && draft.trim() === "") {
        parsed = null;
      } else if (setting.type === "int") {
        parsed = parseInt(draft, 10);
        if (Number.isNaN(parsed)) {
          toast.error(i18nT("Enter a whole number"));
          return;
        }
      } else if (setting.type === "float") {
        parsed = parseFloat(draft);
        if (Number.isNaN(parsed)) {
          toast.error(i18nT("Enter a number"));
          return;
        }
      } else if (setting.type === "bool") {
        parsed = draft.toLowerCase() === "true" || draft === "1";
      }

      await apiFetch("/admin/config", {
        method: "PATCH",
        body: JSON.stringify({ key: setting.key, value: parsed }),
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

  const settingByKey = new Map(config?.editable.map((s) => [s.key, s]) ?? []);
  const availableEmbeddingModels = models.filter((m) => m.supports_embedding);
  const embeddingModelSetting = settingByKey.get("openai_embedding_model");
  const selectedEmbeddingModel =
    typeof embeddingModelSetting?.value === "string"
      ? availableEmbeddingModels.find(
          (model) => model.model_id === embeddingModelSetting.value,
        )
      : null;
  const embeddingWarning =
    config && availableEmbeddingModels.length === 0
      ? i18nT(
          "No embedding-capable provider is configured. AI chat can still run, but semantic document search, document retrieval, and embedding-backed entity tools are disabled.",
        )
      : config && !selectedEmbeddingModel
        ? i18nT(
            "No active embedding model is selected. Lodge will use the best available embedding model automatically, and set dimensions from that model.",
          )
        : null;

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconSettings className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("System Config")}
          </h1>
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="flex items-center gap-1 rounded border border-border px-2 py-1 text-xs hover:bg-surface-hover disabled:opacity-50"
        >
          <IconRefresh size={12} className={loading ? "animate-spin" : ""} />
          {i18nT("Refresh")}
        </button>
      </div>
      <Separator />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      {config && (
        <TabbedSettings
          tabs={[
            {
              key: "resource-limits",
              label: i18nT("Resource limits"),
              content: (
                <ResourceSettings
                  settings={config.editable}
                  usage={config.resource_usage ?? []}
                  readiness={config.resource_readiness}
                  onSaved={load}
                />
              ),
            },
            ...SECTIONS.map((section): SettingsTab => ({
              key: sourceText(section.title),
              label: i18nT(section.title),
              content: (
                <div className="max-w-3xl p-4">
                  <p className="mb-2 text-caption text-muted-foreground/80">
                    {i18nT(section.description)}
                  </p>
                  {sourceText(section.title) === "Active models" &&
                    embeddingWarning && (
                      <div className="mb-3 flex items-start gap-2 rounded border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
                        <IconAlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                        <span>{embeddingWarning}</span>
                      </div>
                    )}
                  <div className="overflow-hidden rounded border border-border">
                    {section.keys.map((key, idx) => {
                      const setting = settingByKey.get(key);
                      if (!setting) return null;
                      const info = KEY_INFO[setting.key];
                      const label = info ? i18nT(info.label) : setting.key;
                      const description = info
                        ? i18nT(info.description)
                        : undefined;
                      const example = info?.example;
                      const isEditing = editing === setting.key;
                      const isModelDropdown = MODEL_DROPDOWN_KEYS.has(
                        setting.key,
                      );
                      const fieldId = `setting-${setting.key}`;
                      const descId = `setting-${setting.key}-desc`;
                      return (
                        <div
                          key={setting.key}
                          className={`flex flex-col gap-1.5 p-3 ${
                            idx > 0 ? "border-t border-border" : ""
                          }`}
                        >
                          <div className="flex items-baseline justify-between gap-3">
                            <div className="flex items-center gap-2">
                              {isEditing ? (
                                <label
                                  htmlFor={fieldId}
                                  className="text-xs font-medium text-foreground"
                                >
                                  {label}
                                </label>
                              ) : (
                                <span className="text-xs font-medium text-foreground">
                                  {label}
                                </span>
                              )}
                              {setting.secret && (
                                <span className="rounded bg-muted px-1 py-0.5 text-[9px] uppercase text-muted-foreground">
                                  {i18nT("secret")}
                                </span>
                              )}
                              {!setting.is_set && (
                                <span className="rounded bg-amber-500/10 px-1 py-0.5 text-[9px] uppercase text-amber-500">
                                  {i18nT("not set")}
                                </span>
                              )}
                            </div>
                            {!isEditing && (
                              <button
                                onClick={() => startEdit(setting)}
                                className="text-caption text-muted-foreground hover:text-primary"
                              >
                                {i18nT("edit")}
                              </button>
                            )}
                          </div>
                          {description && (
                            <p
                              id={descId}
                              className="text-caption leading-relaxed text-muted-foreground"
                            >
                              {description}
                            </p>
                          )}
                          <div className="font-mono text-xs">
                            {isEditing ? (
                              <div className="flex items-center gap-1">
                                {isModelDropdown ? (
                                  <select
                                    id={fieldId}
                                    aria-describedby={
                                      description ? descId : undefined
                                    }
                                    value={draft}
                                    onChange={(e) => setDraft(e.target.value)}
                                    onKeyDown={(e) => {
                                      if (e.key === "Escape") cancelEdit();
                                    }}
                                    autoFocus
                                    className="flex-1 rounded border border-border bg-background px-2 py-1 text-xs outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50"
                                  >
                                    <option value="">
                                      {i18nT("— pick a model —")}
                                    </option>
                                    {models
                                      .filter((m) =>
                                        setting.key === "openai_embedding_model"
                                          ? m.supports_embedding
                                          : !m.supports_embedding,
                                      )
                                      .map((m) => (
                                        <option key={m.id} value={setting.key === "agent_model" ? `${m.provider}:${m.model_id}` : m.model_id}>
                                          {m.display_name} ({m.provider}
                                          {m.embedding_dimensions
                                            ? i18nT(", {value0}d", {
                                                value0: m.embedding_dimensions,
                                              })
                                            : ""}
                                          )
                                        </option>
                                      ))}
                                  </select>
                                ) : (
                                  <SettingInput
                                    setting={setting}
                                    id={fieldId}
                                    describedBy={
                                      description ? descId : undefined
                                    }
                                    draft={draft}
                                    setDraft={setDraft}
                                    placeholder={example}
                                    onEnter={() => saveEdit(setting)}
                                    onEscape={cancelEdit}
                                  />
                                )}
                                <button
                                  onClick={() => saveEdit(setting)}
                                  disabled={saving}
                                  className="rounded p-1 text-green-500 hover:bg-surface-hover disabled:opacity-50"
                                  title={i18nT("Save")}
                                >
                                  <IconCheck size={12} />
                                </button>
                                <button
                                  onClick={cancelEdit}
                                  className="rounded p-1 text-muted-foreground hover:bg-surface-hover"
                                  title={i18nT("Cancel")}
                                >
                                  <IconX size={12} />
                                </button>
                              </div>
                            ) : (
                              <SettingValue setting={setting} />
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              ),
            })),
            {
              key: "system-info",
              label: i18nT("System info"),
              content: (
                <div className="max-w-3xl p-4">
                  <div className="overflow-hidden rounded border border-border">
                    <table className="w-full text-xs">
                      <tbody>
                        {Object.entries(config.system).map(([key, value]) => (
                          <tr
                            key={key}
                            className="border-b border-border last:border-b-0"
                          >
                            <td className="w-56 px-3 py-2 font-medium text-muted-foreground">
                              {key.replace(/_/g, " ")}
                            </td>
                            <td className="px-3 py-2">
                              <SystemValue value={value} />
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ),
            },
          ]}
        />
      )}
    </div>
  );
}
