import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { useI18n } from "@/lib/i18n";
import type { AIFundingPolicy } from "./TenantResourceSettings";

interface CreditModel {
  provider: string;
  provider_name: string;
  model: string;
  name: string;
  input_price_per_1m: number;
  output_price_per_1m: number;
}

interface FundingView {
  policy: AIFundingPolicy | null;
  usage: { consumed_usd: number; remaining_usd: number } | null;
  credit_models: CreditModel[];
}

const LAST_MODEL_KEY = "lodge.admin.aiCredits.lastModel";
const DEFAULT_MONTHLY_USD = 25;
const inputClass =
  "min-w-0 rounded border border-border bg-background px-2 py-1 text-sm";

const routeKey = (route: { provider: string; model: string }) =>
  `${route.provider}/${route.model}`;

function providerGroups(models: CreditModel[]): [string, CreditModel[]][] {
  const groups = new Map<string, CreditModel[]>();
  for (const model of models)
    groups.set(model.provider_name, [
      ...(groups.get(model.provider_name) ?? []),
      model,
    ]);
  return [...groups.entries()];
}

function rememberedModel(): string | null {
  try {
    return window.localStorage.getItem(LAST_MODEL_KEY);
  } catch {
    return null;
  }
}

function rememberModel(key: string) {
  try {
    window.localStorage.setItem(LAST_MODEL_KEY, key);
  } catch {
    // Storage can be unavailable (private mode); the choice is just not remembered.
  }
}

/** The pinned model, else the last one chosen here, else the cheapest. */
function initialModelKey(view: FundingView): string {
  const pinned = view.policy?.agent_model;
  const options = view.credit_models.map(routeKey);
  const preferred = [pinned ? routeKey(pinned) : null, rememberedModel()];
  return (
    preferred.find((key) => key && options.includes(key)) ?? options[0] ?? ""
  );
}

/** One step to have Lodge pay a tenant's AI on one model, up to a monthly amount. */
export function TenantAICredits({
  tenantId,
  onChanged,
}: {
  tenantId: string;
  onChanged: (policy: AIFundingPolicy | null) => void;
}) {
  const { t: i18nT, formatNumber } = useI18n();
  const loadFailed = i18nT("Could not load AI credits");
  const usd = (value: number) =>
    formatNumber(value, { style: "currency", currency: "USD" });
  const [view, setView] = useState<FundingView | null>(null);
  const [modelKey, setModelKey] = useState("");
  const [amount, setAmount] = useState<number>(DEFAULT_MONTHLY_USD);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fundingUrl = `/admin/tenants/${encodeURIComponent(tenantId)}/ai-funding`;
  const creditsUrl = `/admin/tenants/${encodeURIComponent(tenantId)}/ai-credits`;

  // Only state setters inside, so it is stable and safe as an effect dependency.
  const adopt = useCallback((next: FundingView) => {
    setView(next);
    setModelKey(initialModelKey(next));
    if (next.policy?.agent_model) setAmount(next.policy.included_monthly_usd);
  }, []);

  useEffect(() => {
    let active = true;
    apiFetch<FundingView>(fundingUrl)
      .then((next) => {
        if (active) adopt(next);
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof Error ? err.message : loadFailed);
      });
    return () => {
      active = false;
    };
  }, [adopt, fundingUrl, loadFailed]);

  const run = async (request: () => Promise<FundingView>, done: string) => {
    setBusy(true);
    setError(null);
    try {
      const next = await request();
      adopt(next);
      onChanged(next.policy);
      toast.success(done);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : i18nT("Could not save AI credits"),
      );
    } finally {
      setBusy(false);
    }
  };

  const grant = () => {
    const chosen = view?.credit_models.find((m) => routeKey(m) === modelKey);
    if (!chosen) return;
    rememberModel(modelKey);
    void run(
      () =>
        apiFetch<FundingView>(creditsUrl, {
          method: "PUT",
          body: JSON.stringify({
            provider: chosen.provider,
            model: chosen.model,
            monthly_usd: amount,
          }),
        }),
      i18nT("AI credits saved"),
    );
  };

  const revoke = () =>
    void run(
      () => apiFetch<FundingView>(creditsUrl, { method: "DELETE" }),
      i18nT("AI credits removed"),
    );

  if (!view)
    return (
      <section className="space-y-1 text-sm">
        <h3 className="font-medium">{i18nT("AI credits")}</h3>
        <p className="text-xs text-muted-foreground">
          {error ?? i18nT("Loading AI credits…")}
        </p>
      </section>
    );

  const pinned = view.policy?.agent_model ?? null;
  const pinnedName =
    view.credit_models.find((m) => pinned && routeKey(m) === routeKey(pinned))
      ?.name ?? (pinned ? `${pinned.provider} / ${pinned.model}` : "");
  const status = pinned
    ? i18nT(
        "Lodge pays up to {amount} a month on {model}. {used} used this month.",
        {
          amount: usd(view.policy?.included_monthly_usd ?? 0),
          model: pinnedName,
          used: usd(view.usage?.consumed_usd ?? 0),
        },
      )
    : view.policy?.mode === "customer_only"
      ? i18nT("No AI credits. This workspace runs on its own AI keys.")
      : i18nT(
          "No AI credits set here. This workspace follows its included AI setting below.",
        );
  const valid = Boolean(modelKey) && Number.isFinite(amount) && amount > 0;

  return (
    <section className="space-y-2 text-sm" data-testid="tenant-ai-credits">
      <h3 className="font-medium">{i18nT("AI credits")}</h3>
      <p>{status}</p>
      {view.credit_models.length === 0 ? (
        <p className="text-xs text-muted-foreground">
          {i18nT(
            "No model can carry credits yet. Credits need a priced chat model with tools and images, on a provider Lodge has a key for.",
          )}
        </p>
      ) : (
        <div className="flex flex-wrap items-end gap-2">
          <label className="flex basis-full flex-col gap-1 text-xs">
            <span className="text-muted-foreground">
              {i18nT("Model (USD per 1M tokens)")}
            </span>
            <select
              aria-label={i18nT("Credit model")}
              className={inputClass}
              value={modelKey}
              onChange={(event) => setModelKey(event.target.value)}
              disabled={busy}
            >
              {providerGroups(view.credit_models).map(([label, models]) => (
                <optgroup key={label} label={label}>
                  {models.map((model) => (
                    <option key={routeKey(model)} value={routeKey(model)}>
                      {i18nT("{name}: {input} in, {output} out", {
                        name: model.name,
                        input: model.input_price_per_1m,
                        output: model.output_price_per_1m,
                      })}
                    </option>
                  ))}
                </optgroup>
              ))}
            </select>
          </label>
          <label className="flex w-36 flex-col gap-1 text-xs">
            <span className="text-muted-foreground">
              {i18nT("Credits per month (USD)")}
            </span>
            <input
              aria-label={i18nT("Credits per month (USD)")}
              className={inputClass}
              type="number"
              min="1"
              step="1"
              value={Number.isFinite(amount) ? amount : ""}
              onChange={(event) =>
                setAmount(
                  event.target.value === "" ? NaN : Number(event.target.value),
                )
              }
              disabled={busy}
            />
          </label>
          <button
            type="button"
            className="rounded border border-border bg-primary px-3 py-1 text-primary-foreground disabled:opacity-50"
            onClick={grant}
            disabled={busy || !valid}
          >
            {pinned ? i18nT("Update credits") : i18nT("Give credits")}
          </button>
          {pinned && (
            <button
              type="button"
              className="rounded border border-border px-3 py-1 disabled:opacity-50"
              onClick={revoke}
              disabled={busy}
            >
              {i18nT("Remove credits")}
            </button>
          )}
        </div>
      )}
      <p className="text-xs text-muted-foreground">
        {i18nT(
          "Every AI feature in this workspace runs on the chosen model with Lodge's keys, and search uses Lodge's embedding model. When the month's credits are used, AI pauses until the first of the next month (UTC). Removing credits returns the workspace to its own AI keys.",
        )}
      </p>
      {error && <p className="text-xs text-destructive">{error}</p>}
    </section>
  );
}
