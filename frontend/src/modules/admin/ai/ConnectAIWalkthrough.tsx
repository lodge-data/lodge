import { useState } from "react";

import { extractErrorMessage } from "@/api/response";
import {
  ConfigurationFieldLabel,
  ConfigurationWalkthrough,
} from "@/components/workbench/ConfigurationWalkthrough";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import { FIELD_CLASS } from "@/modules/setup/fieldStyles";
import {
  connectAgentModel,
  connectEmbeddingModel,
  connection,
  ENDPOINT_REQUIRED,
  type AISetupStatus,
} from "./aiSetupApi";

interface RouteDraft {
  provider: string;
  model: string;
  apiKey: string;
  apiBase: string;
}

/** Connects the workspace's own chat model and search (embedding) model.
 *  Every key is tested with a live call on save; nothing is stored until the
 *  provider accepts it. */
export function ConnectAIWalkthrough({
  status,
  onClose,
  onSaved,
}: {
  status: AISetupStatus;
  onClose: () => void;
  onSaved: (status: AISetupStatus) => void;
}) {
  const { t: i18nT } = useI18n();
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [chat, setChat] = useState<RouteDraft>(() => initialChat(status));
  const [search, setSearch] = useState<RouteDraft>(() => initialSearch(status));

  const keySaved = (provider: string) =>
    status.providers.some((item) => item.provider === provider && item.key_saved);
  // The search step reuses a key typed for the same provider in the chat step.
  const searchKey =
    search.apiKey || (search.provider === chat.provider ? chat.apiKey : "");
  const chatReady = routeReady(chat, keySaved(chat.provider));
  const searchReady = routeReady(
    { ...search, apiKey: searchKey },
    keySaved(search.provider),
  );
  const canContinue = step === 0 ? chatReady : step === 1 ? searchReady : true;

  async function save() {
    setBusy(true);
    setError(null);
    try {
      // Each save answers with the new status. Report the chat save at once
      // so the page is current even if the search save then fails.
      onSaved(
        await connectAgentModel(
          connection(chat.provider, chat.model, chat.apiKey, chat.apiBase),
        ),
      );
      onSaved(
        await connectEmbeddingModel(
          connection(search.provider, search.model, searchKey, search.apiBase),
        ),
      );
      onClose();
    } catch (failure) {
      setError(extractErrorMessage(failure, i18nT("Could not connect your AI.")));
    } finally {
      setBusy(false);
    }
  }

  const chatModels = status.agent_models.filter(
    (item) => item.provider === chat.provider,
  );
  const searchChoices = status.embedding_models.filter(
    (item) => !status.embedding.locked || item.model === status.embedding.model,
  );

  return (
    <ConfigurationWalkthrough
      open
      onOpenChange={(open) => !open && onClose()}
      title={i18nT("Connect your AI")}
      steps={[i18nT("Chat model"), i18nT("Search model"), i18nT("Review")]}
      step={step}
      busy={busy}
      error={error}
      canContinue={canContinue}
      onBack={() => setStep((current) => Math.max(0, current - 1))}
      onContinue={() => setStep((current) => Math.min(2, current + 1))}
      onSubmit={() => void save()}
      submitLabel={i18nT("Test and connect")}
      submitTestId="connect-ai-submit"
    >
      {step === 0 ? (
        <div className="space-y-3 text-sm" data-testid="connect-ai-chat">
          <p>
            {i18nT(
              "Lodge runs chat, extraction and matching on a model you choose, billed by your provider to your own account. Lodge never supplies its own AI for this organization.",
            )}
          </p>
          <p className="text-muted-foreground">
            {i18nT(
              "You can also work with Lodge from Claude or ChatGPT over MCP. Those assistants use your subscription with them, but Lodge's own features still need the model you connect here.",
            )}
          </p>
          <label className="block space-y-1">
            <span>{i18nT("Provider")}</span>
            <select
              className={FIELD_CLASS}
              value={chat.provider}
              onChange={(event) =>
                setChat({
                  provider: event.target.value,
                  model: firstModel(status, event.target.value),
                  apiKey: "",
                  apiBase: "",
                })
              }
              data-testid="connect-ai-chat-provider"
            >
              {chatProviders(status).map((item) => (
                <option key={item.provider} value={item.provider}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
          <label className="block space-y-1">
            <ConfigurationFieldLabel
              label={i18nT("Model")}
              help={i18nT(
                "Only models that can call tools are listed, because Lodge's agent works through tools.",
              )}
            />
            <select
              className={FIELD_CLASS}
              value={chat.model}
              onChange={(event) => setChat({ ...chat, model: event.target.value })}
              data-testid="connect-ai-chat-model"
            >
              {chatModels.length === 0 ? (
                <option value="">{i18nT("No tool-capable models for this provider")}</option>
              ) : null}
              {chatModels.map((item) => (
                <option key={item.model} value={item.model}>
                  {item.model}
                </option>
              ))}
            </select>
          </label>
          <KeyFields
            draft={chat}
            placeholder={
              keySaved(chat.provider) ? i18nT("Leave blank to keep the saved key") : ""
            }
            onChange={setChat}
            testId="connect-ai-chat"
          />
        </div>
      ) : step === 1 ? (
        <div className="space-y-3 text-sm" data-testid="connect-ai-search">
          <p>
            {i18nT(
              "Search turns your documents and records into vectors with an embedding model. Pick one of the models below; each produces vectors Lodge can store.",
            )}
          </p>
          {status.embedding.locked ? (
            <p className="text-muted-foreground">
              {i18nT(
                "This organization already has search vectors from its current model, so the model stays the same. You can still replace the key.",
              )}
            </p>
          ) : null}
          <label className="block space-y-1">
            <span>{i18nT("Embedding model")}</span>
            <select
              className={FIELD_CLASS}
              value={`${search.provider}:${search.model}`}
              disabled={status.embedding.locked}
              onChange={(event) => {
                const [provider, ...rest] = event.target.value.split(":");
                setSearch({ provider, model: rest.join(":"), apiKey: "", apiBase: "" });
              }}
              data-testid="connect-ai-search-model"
            >
              {searchChoices.map((item) => (
                <option key={`${item.provider}:${item.model}`} value={`${item.provider}:${item.model}`}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
          <KeyFields
            draft={search}
            placeholder={
              search.provider === chat.provider && chat.apiKey
                ? i18nT("Leave blank to use the key you entered for the chat model")
                : keySaved(search.provider)
                  ? i18nT("Leave blank to keep the saved key")
                  : ""
            }
            onChange={setSearch}
            testId="connect-ai-search"
          />
        </div>
      ) : (
        <dl
          className="grid grid-cols-[10rem_minmax(0,1fr)] gap-x-3 gap-y-2 text-sm"
          data-testid="connect-ai-review"
        >
          <dt className="text-muted-foreground">{i18nT("Chat model")}</dt>
          <dd>{`${providerLabel(status, chat.provider)} ${chat.model}`}</dd>
          <dt className="text-muted-foreground">{i18nT("Chat key")}</dt>
          <dd>{chat.apiKey ? i18nT("New key") : i18nT("Saved key")}</dd>
          <dt className="text-muted-foreground">{i18nT("Search model")}</dt>
          <dd>{`${providerLabel(status, search.provider)} ${search.model}`}</dd>
          <dt className="text-muted-foreground">{i18nT("Search key")}</dt>
          <dd>{searchKey ? i18nT("New key") : i18nT("Saved key")}</dd>
          <dd className="col-span-2 text-muted-foreground">
            {i18nT(
              "Lodge makes one small test call with each key before saving it. Your provider bills that call to your account.",
            )}
          </dd>
        </dl>
      )}
    </ConfigurationWalkthrough>
  );
}

function KeyFields({
  draft,
  placeholder,
  onChange,
  testId,
}: {
  draft: RouteDraft;
  placeholder: string;
  onChange: (draft: RouteDraft) => void;
  testId: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <>
      <label className="block space-y-1">
        <span>{i18nT("API key")}</span>
        <Input
          type="password"
          autoComplete="off"
          value={draft.apiKey}
          placeholder={placeholder}
          onChange={(event) => onChange({ ...draft, apiKey: event.target.value })}
          data-testid={`${testId}-key`}
        />
      </label>
      {ENDPOINT_REQUIRED.has(draft.provider) ? (
        <label className="block space-y-1">
          <ConfigurationFieldLabel
            label={i18nT("Endpoint")}
            help={i18nT(
              "The https address of your deployment, for example https://your-resource.openai.azure.com/openai/v1. Leave blank to keep the saved endpoint.",
            )}
          />
          <Input
            value={draft.apiBase}
            placeholder="https://your-resource.openai.azure.com/openai/v1"
            onChange={(event) => onChange({ ...draft, apiBase: event.target.value })}
            data-testid={`${testId}-endpoint`}
          />
        </label>
      ) : null}
    </>
  );
}

function routeReady(draft: RouteDraft, keySaved: boolean): boolean {
  if (!draft.provider || !draft.model) return false;
  if (!draft.apiKey.trim() && !keySaved) return false;
  const base = draft.apiBase.trim();
  return !base || base.startsWith("https://");
}

/** Providers with at least one model the agent can run on. */
function chatProviders(status: AISetupStatus): AISetupStatus["providers"] {
  return status.providers.filter((item) =>
    status.agent_models.some((model) => model.provider === item.provider),
  );
}

function firstModel(status: AISetupStatus, provider: string): string {
  return status.agent_models.find((item) => item.provider === provider)?.model ?? "";
}

function providerLabel(status: AISetupStatus, provider: string): string {
  return status.providers.find((item) => item.provider === provider)?.label ?? provider;
}

function initialChat(status: AISetupStatus): RouteDraft {
  const provider = status.agent.provider ?? chatProviders(status)[0]?.provider ?? "";
  return {
    provider,
    model: status.agent.model ?? firstModel(status, provider),
    apiKey: "",
    apiBase: "",
  };
}

function initialSearch(status: AISetupStatus): RouteDraft {
  const fallback = status.embedding_models[0];
  return {
    provider: status.embedding.provider ?? fallback?.provider ?? "",
    model: status.embedding.model ?? fallback?.model ?? "",
    apiKey: "",
    apiBase: "",
  };
}
