import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import type { AIFundingPolicy } from "./TenantResourceSettings";

interface Model {
  provider: string;
  model: string;
  name: string;
  embedding: boolean;
  priced: boolean;
}
interface Credential {
  configured: boolean;
  api_base: string;
}
interface Setup {
  policy: AIFundingPolicy | null;
  credentials: Record<string, Credential>;
  providers: { id: string; name: string; default_api_base: string }[];
  models: Model[];
  usage: { consumed_usd: number; remaining_usd: number } | null;
}
interface KeyDraft {
  dedicated: boolean;
  api_key: string;
  api_base: string;
}
const input =
  "w-full rounded border border-border bg-background px-2 py-1.5 text-sm";
const steps = ["Allowance", "Included models", "Who pays", "Review"];

export function TenantAIFundingWalkthrough({
  tenantId,
  tenantName,
  onClose,
  onSaved,
}: {
  tenantId: string;
  tenantName: string;
  onClose: () => void;
  onSaved: (policy: AIFundingPolicy) => void;
}) {
  const [setup, setSetup] = useState<Setup | null>(null);
  const [policy, setPolicy] = useState<AIFundingPolicy>({
    included_monthly_usd: 0,
    included_models: [],
    after_allowance: "customer_key",
    customer_provider: null,
    customer_model: null,
    request_reservation_usd: 0.1,
  });
  const [keys, setKeys] = useState<Record<string, KeyDraft>>({});
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const url = `/admin/tenants/${encodeURIComponent(tenantId)}/ai-funding`;
  useEffect(() => {
    let active = true;
    apiFetch<Setup>(url)
      .then((value) => {
        if (!active) return;
        setSetup(value);
        if (value.policy)
          setPolicy({
            ...value.policy,
            included_models: value.policy.included_models ?? [],
          });
        setKeys(
          Object.fromEntries(
            value.providers.map((provider) => [
              provider.id,
              {
                dedicated: !!value.credentials[provider.id]?.configured,
                api_key: "",
                api_base:
                  value.credentials[provider.id]?.api_base ??
                  provider.default_api_base,
              },
            ]),
          ),
        );
      })
      .catch((err: unknown) => {
        if (active)
          setError(
            err instanceof Error ? err.message : "Could not load AI funding",
          );
      });
    return () => {
      active = false;
    };
  }, [url]);
  const selected = policy.included_models ?? [];
  const providers = [...new Set(selected.map((model) => model.provider))];
  const valid =
    step === 0
      ? Number.isFinite(policy.included_monthly_usd) &&
        policy.included_monthly_usd >= 0
      : step === 2
        ? providers.every((provider) => {
            const key = keys[provider];
            return (
              key &&
              (!key.dedicated ||
                ((key.api_key.trim() ||
                  setup?.credentials[provider]?.configured) &&
                  key.api_base.startsWith("https://")))
            );
          })
        : true;
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await apiFetch<Setup>(url, {
        method: "PUT",
        body: JSON.stringify({
          policy: {
            ...policy,
            // Including any model means Lodge pays for it, which a
            // customer-only (self-serve) tenant would otherwise refuse.
            mode: selected.length > 0 ? "funded" : policy.mode,
            // A pinned credit model must stay included; drop the pin when
            // the admin removed that model here.
            agent_model:
              policy.agent_model &&
              selected.some(
                (item) =>
                  item.provider === policy.agent_model?.provider &&
                  item.model === policy.agent_model?.model,
              )
                ? policy.agent_model
                : null,
            customer_provider: null,
            customer_model: null,
          },
          credentials: providers.map((provider) => {
            const key = keys[provider];
            return key.dedicated
              ? {
                  provider,
                  api_key: key.api_key.trim() || null,
                  api_base: key.api_base,
                }
              : { provider, use_deployment_default: true };
          }),
        }),
      });
      if (result.policy) onSaved(result.policy);
      onClose();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Could not save AI funding",
      );
    } finally {
      setBusy(false);
    }
  };
  return (
    <ConfigurationWalkthrough
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      title={`Included AI — ${tenantName}`}
      steps={steps}
      step={step}
      busy={busy}
      canContinue={!!setup && !!valid}
      error={error}
      onBack={() => setStep(step - 1)}
      onContinue={() => setStep(step + 1)}
      onSubmit={save}
      submitLabel="Save AI allowance"
    >
      {!setup ? (
        <p>Loading AI funding…</p>
      ) : (
        <div className="space-y-4 text-sm">
          {step === 0 && (
            <>
              <p>
                Set one monthly allowance shared by LLM and embedding usage,
                measured at provider cost.
              </p>
              <label className="block space-y-1">
                Included AI per month (USD)
                <input
                  className={input}
                  type="number"
                  min="0"
                  step="0.01"
                  value={policy.included_monthly_usd}
                  onChange={(event) =>
                    setPolicy({
                      ...policy,
                      included_monthly_usd:
                        event.target.value === ""
                          ? NaN
                          : Number(event.target.value),
                    })
                  }
                />
              </label>
              <p className="text-xs text-muted-foreground">
                Resets on the first of each month in UTC. Accepted requests
                finish in full; their final cost can exceed the remaining
                allowance.
              </p>
              {setup.usage && (
                <p>
                  Used this month: ${setup.usage.consumed_usd.toFixed(2)}.
                  Changing the allowance does not reset usage.
                </p>
              )}
            </>
          )}
          {step === 1 && (
            <>
              <p>
                Select the models Lodge pays for. Any other model uses the
                tenant’s own provider key immediately.
              </p>
              {setup.policy?.included_models == null && setup.policy && (
                <p className="text-xs text-muted-foreground">
                  This tenant previously had unrestricted model coverage. Select
                  the models to include before saving.
                </p>
              )}
              <input
                className={input}
                aria-label="Find models"
                placeholder="Find an LLM or embedding model"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
              <div className="max-h-72 overflow-y-auto divide-y divide-border border border-border">
                {setup.models
                  .filter((model) =>
                    `${model.name} ${model.model} ${model.provider}`
                      .toLowerCase()
                      .includes(search.toLowerCase()),
                  )
                  .map((model) => {
                    const checked = selected.some(
                      (item) =>
                        item.provider === model.provider &&
                        item.model === model.model,
                    );
                    return (
                      <label
                        key={`${model.provider}/${model.model}`}
                        className="flex items-center gap-2 px-2 py-2"
                      >
                        <input
                          type="checkbox"
                          disabled={!model.priced && !checked}
                          checked={checked}
                          onChange={() =>
                            setPolicy({
                              ...policy,
                              included_models: checked
                                ? selected.filter(
                                    (item) =>
                                      !(
                                        item.provider === model.provider &&
                                        item.model === model.model
                                      ),
                                  )
                                : [
                                    ...selected,
                                    {
                                      provider: model.provider,
                                      model: model.model,
                                    },
                                  ],
                            })
                          }
                        />
                        <span className="min-w-0 flex-1 break-words">
                          {model.name}
                          <span className="block text-xs text-muted-foreground">
                            {model.provider} / {model.model}
                          </span>
                        </span>
                        <span className="text-xs text-muted-foreground">
                          {!model.priced
                            ? "Pricing required"
                            : model.embedding
                              ? "Embeddings"
                              : "LLM"}
                        </span>
                      </label>
                    );
                  })}
              </div>
              <div className="max-h-28 overflow-y-auto">
                {selected
                  .filter(
                    (item) =>
                      !setup.models.some(
                        (model) =>
                          model.provider === item.provider &&
                          model.model === item.model,
                      ),
                  )
                  .map((item) => (
                    <div
                      key={`${item.provider}/${item.model}`}
                      className="flex items-center justify-between gap-2"
                    >
                      <span>
                        {item.provider} / {item.model} (unavailable)
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          setPolicy({
                            ...policy,
                            included_models: selected.filter(
                              (route) => route !== item,
                            ),
                          })
                        }
                      >
                        Remove
                      </button>
                    </div>
                  ))}
              </div>
              <p>
                {selected.length} models included. Selecting none makes all
                models tenant-funded.
              </p>
              <p className="text-xs text-muted-foreground">
                Coverage does not change the active model. Embedding models stay
                unchanged when the payer switches.
              </p>
            </>
          )}
          {step === 2 && (
            <>
              <label className="block space-y-1">
                After the allowance is used
                <select
                  className={input}
                  value={policy.after_allowance}
                  onChange={(e) =>
                    setPolicy({
                      ...policy,
                      after_allowance: e.target
                        .value as AIFundingPolicy["after_allowance"],
                    })
                  }
                >
                  <option value="customer_key">
                    Use the tenant’s key for the same model
                  </option>
                  <option value="pause">Pause included models</option>
                  <option value="bill">
                    Keep using Lodge’s key and bill the excess at cost
                  </option>
                </select>
              </label>
              <p className="text-xs text-muted-foreground">
                Models outside the included set always use tenant keys. If the
                required tenant key is missing, the request stops; Lodge’s key
                is never used as a fallback.
              </p>
              {providers.map((provider) => {
                const key = keys[provider];
                const change = (patch: Partial<KeyDraft>) =>
                  setKeys({ ...keys, [provider]: { ...key, ...patch } });
                return (
                  <fieldset
                    key={provider}
                    className="space-y-2 border-t border-border pt-3"
                  >
                    <legend className="font-medium">
                      {
                        setup.providers.find((item) => item.id === provider)
                          ?.name
                      }{" "}
                      — Lodge-paid credentials
                    </legend>
                    <select
                      className={input}
                      aria-label={`${provider} funding key source`}
                      value={key.dedicated ? "dedicated" : "deployment"}
                      onChange={(e) =>
                        change({ dedicated: e.target.value === "dedicated" })
                      }
                    >
                      <option value="deployment">
                        Use deployment credentials
                      </option>
                      <option value="dedicated">
                        Dedicated Lodge-paid key for this tenant
                      </option>
                    </select>
                    {key.dedicated && (
                      <>
                        <label className="block space-y-1">
                          API key
                          <input
                            className={input}
                            type="password"
                            autoComplete="new-password"
                            value={key.api_key}
                            placeholder={
                              setup.credentials[provider]?.configured
                                ? "Configured — leave blank to keep"
                                : "Enter Lodge-paid key"
                            }
                            onChange={(e) =>
                              change({ api_key: e.target.value })
                            }
                          />
                        </label>
                        <label className="block space-y-1">
                          Provider endpoint
                          <input
                            className={input}
                            type="url"
                            value={key.api_base}
                            onChange={(e) =>
                              change({ api_base: e.target.value })
                            }
                          />
                        </label>
                      </>
                    )}
                  </fieldset>
                );
              })}
            </>
          )}
          {step === 3 && (
            <>
              <p className="font-medium">
                ${policy.included_monthly_usd.toFixed(2)} per month for{" "}
                {selected.length} included models.
              </p>
              <ul className="max-h-48 overflow-y-auto divide-y divide-border border border-border">
                {selected.map((item) => (
                  <li
                    className="break-words px-2 py-2"
                    key={`${item.provider}/${item.model}`}
                  >
                    {item.provider} / {item.model}
                  </li>
                ))}
              </ul>
              <p>
                After the allowance:{" "}
                {policy.after_allowance === "customer_key"
                  ? "the tenant pays their provider using their own key, keeping the same model."
                  : policy.after_allowance === "bill"
                    ? "Lodge continues paying and invoices the excess at cost."
                    : "new requests for included models pause."}
              </p>
              <p>Other models: tenant-funded from the first request.</p>
              {providers.map((provider) => (
                <p key={provider}>
                  {provider}:{" "}
                  {keys[provider].dedicated
                    ? "dedicated Lodge-paid key"
                    : "deployment credentials"}
                  .
                </p>
              ))}
              <p className="text-xs text-muted-foreground">
                Tenant keys are managed separately in tenant provider settings.
                This does not change the active LLM or embedding model.
              </p>
            </>
          )}
        </div>
      )}
    </ConfigurationWalkthrough>
  );
}
