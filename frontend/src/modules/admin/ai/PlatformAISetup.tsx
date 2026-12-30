import { useCallback, useEffect, useState, type FormEvent } from "react";
import { IconCircleCheck, IconCircleDashed } from "@tabler/icons-react";

import type { LLMModel } from "@/api/adminTypes";
import { apiFetch } from "@/api/client";
import { extractErrorMessage } from "@/api/response";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import { PROVIDER_OPTIONS } from "@/modules/admin/providerOptions";
import type { ConfigResponse } from "@/modules/admin/systemConfig/types";
import { FIELD_CLASS } from "@/modules/setup/fieldStyles";
import { ENDPOINT_REQUIRED } from "./aiSetupApi";

interface Loaded {
  models: LLMModel[];
  config: ConfigResponse;
}

interface ProviderTest {
  ok: boolean;
  detail?: string;
}

// These settings belong to the installation. Opened inside a project, a call
// would otherwise carry that project's organization, which may not change them.
const forInstallation = <T,>(path: string, init: RequestInit = {}): Promise<T> =>
  apiFetch<T>(path, { ...init, headers: { "X-Tenant-Id": "" } });

/** The chat model this installation provides, for the person who runs it.
 *  Saves the provider key, tests it, and only then makes the model the default. */
export function PlatformAISetup({ onConnected }: { onConnected?: () => void } = {}) {
  const { t: i18nT } = useI18n();
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [provider, setProvider] = useState("openai");
  const [model, setModel] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [apiBase, setApiBase] = useState("");

  const load = useCallback(async () => {
    const [models, config] = await Promise.all([
      forInstallation<LLMModel[]>("/admin/models"),
      forInstallation<ConfigResponse>("/admin/config"),
    ]);
    return { models, config };
  }, []);

  useEffect(() => {
    let current = true;
    load().then(
      (next) => {
        if (current) setLoaded(next);
      },
      (failure) => {
        if (current) {
          setError(extractErrorMessage(failure, i18nT("Could not load AI settings.")));
        }
      },
    );
    return () => {
      current = false;
    };
  }, [i18nT, load]);

  if (!loaded) {
    return error ? (
      <p role="alert" className="text-sm text-destructive">
        {error}
      </p>
    ) : null;
  }

  const chatModels = loaded.models.filter((item) => item.enabled && item.supports_tools);
  const providers = PROVIDER_OPTIONS.filter((option) =>
    chatModels.some((item) => item.provider === option.value),
  );
  const chosen = String(
    loaded.config.editable.find((entry) => entry.key === "agent_model")?.value ?? "",
  );
  const active = chatModels.find(
    (item) =>
      item.available && (`${item.provider}:${item.model_id}` === chosen || item.model_id === chosen),
  );
  const keySaved = loaded.config.editable.some(
    (entry) => entry.key === `provider_${provider}_api_key` && entry.is_set,
  );
  const endpointSaved = loaded.config.editable.some(
    (entry) => entry.key === `provider_${provider}_api_base` && !!entry.value,
  );
  const needsEndpoint = ENDPOINT_REQUIRED.has(provider);
  const ready =
    !!model &&
    (!!apiKey.trim() || keySaved) &&
    (!needsEndpoint || !!apiBase.trim() || endpointSaved);

  async function connect(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (needsEndpoint && apiBase.trim()) {
        await saveSetting(`provider_${provider}_api_base`, apiBase.trim());
      }
      if (apiKey.trim()) await saveSetting(`provider_${provider}_api_key`, apiKey.trim());
      const test = await forInstallation<ProviderTest>(`/admin/providers/${provider}/test`, {
        method: "POST",
      });
      if (!test.ok) {
        setError(providerMessage(test.detail) || i18nT("Could not connect your AI."));
        return;
      }
      await saveSetting("agent_model", `${provider}:${model}`);
      setLoaded(await load());
      setApiKey("");
      setEditing(false);
      onConnected?.();
    } catch (failure) {
      setError(extractErrorMessage(failure, i18nT("Could not connect your AI.")));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="rounded-md border" data-testid="platform-ai">
      <div className="flex items-start gap-3 p-3 text-sm">
        {active ? (
          <IconCircleCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" aria-hidden />
        ) : (
          <IconCircleDashed className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
        )}
        <div className="min-w-0 flex-1">
          <p className="font-medium">{i18nT("Chat model")}</p>
          <p className="text-muted-foreground">
            {i18nT("Chat, extraction, matching review and agent tasks")}
          </p>
        </div>
        <p className="min-w-0 break-words text-right" data-testid="platform-ai-status">
          {active ? `${active.provider} ${active.model_id}` : i18nT("Not connected")}
        </p>
        {active && !editing ? (
          <Button type="button" size="sm" variant="outline" onClick={() => setEditing(true)}>
            {i18nT("Change")}
          </Button>
        ) : null}
      </div>
      {!active || editing ? (
        <form className="space-y-3 border-t p-3 text-sm" onSubmit={(event) => void connect(event)}>
          <label className="block space-y-1">
            <span>{i18nT("Provider")}</span>
            <select
              className={FIELD_CLASS}
              value={provider}
              disabled={busy}
              onChange={(event) => {
                setProvider(event.target.value);
                setModel("");
                setApiKey("");
                setApiBase("");
                setError(null);
              }}
              data-testid="platform-ai-provider"
            >
              {providers.map((option) => (
                <option key={option.value} value={option.value}>
                  {i18nT(option.label)}
                </option>
              ))}
            </select>
          </label>
          <label className="block space-y-1">
            <span>{i18nT("API key")}</span>
            <Input
              type="password"
              autoComplete="off"
              value={apiKey}
              disabled={busy}
              placeholder={keySaved ? i18nT("Leave blank to keep the saved key") : ""}
              onChange={(event) => setApiKey(event.target.value)}
              data-testid="platform-ai-key"
            />
          </label>
          {needsEndpoint ? (
            <label className="block space-y-1">
              <span>{i18nT("Endpoint")}</span>
              <Input
                value={apiBase}
                disabled={busy}
                placeholder="https://your-resource.openai.azure.com/openai/v1"
                onChange={(event) => setApiBase(event.target.value)}
                data-testid="platform-ai-endpoint"
              />
            </label>
          ) : null}
          <label className="block space-y-1">
            <span>{i18nT("Model")}</span>
            <select
              className={FIELD_CLASS}
              value={model}
              disabled={busy}
              onChange={(event) => setModel(event.target.value)}
              data-testid="platform-ai-model"
            >
              <option value="">{i18nT("Choose a model")}</option>
              {chatModels
                .filter((item) => item.provider === provider)
                .map((item) => (
                  <option key={item.id} value={item.model_id}>
                    {item.display_name || item.model_id}
                  </option>
                ))}
            </select>
          </label>
          {error ? (
            <p role="alert" className="break-words text-destructive">
              {error}
            </p>
          ) : null}
          <div className="flex gap-2">
            <Button type="submit" size="sm" disabled={!ready || busy} data-testid="platform-ai-submit">
              {i18nT("Test and connect")}
            </Button>
            {active ? (
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() => {
                  setEditing(false);
                  setError(null);
                }}
              >
                {i18nT("Cancel")}
              </Button>
            ) : null}
          </div>
        </form>
      ) : null}
    </section>
  );
}

function saveSetting(key: string, value: string): Promise<unknown> {
  return forInstallation("/admin/config", {
    method: "PATCH",
    body: JSON.stringify({ key, value }),
  });
}

/** The readable sentence inside a provider's error body, else the body itself. */
function providerMessage(detail: string | undefined): string {
  const quoted = detail?.match(/"message"\s*:\s*("(?:[^"\\]|\\.)*")/)?.[1];
  return quoted ? String(JSON.parse(quoted)) : (detail ?? "");
}
