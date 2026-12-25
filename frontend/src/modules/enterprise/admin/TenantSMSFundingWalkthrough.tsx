import { useEffect, useState } from "react";
import { IconExternalLink } from "@tabler/icons-react";
import { apiFetch } from "@/api/client";
import { extractErrorMessage } from "@/api/response";
import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import { useI18n } from "@/lib/i18n";

export interface SMSFundingPolicy {
  included_monthly_usd: number;
  after_allowance: "pause" | "bill";
  reservation_usd_per_segment: number;
}

interface Setup {
  policy: SMSFundingPolicy | null;
  credential: { account_sid: string; messaging_service_sid: string } | null;
  usage: { consumed_usd: number; remaining_usd: number; next_payer: string } | null;
}

const input = "w-full rounded border border-border bg-background px-2 py-1.5 text-sm";

/** Sets up texting Lodge pays for, for one organization: its own Twilio
 *  subaccount and messaging service (US A2P 10DLC registers the organization
 *  as the sender, and replies route per service), then the monthly amount. */
export function TenantSMSFundingWalkthrough({
  tenantId,
  tenantName,
  onClose,
  onSaved,
}: {
  tenantId: string;
  tenantName: string;
  onClose: () => void;
  onSaved: (policy: SMSFundingPolicy | null) => void;
}) {
  const { t: i18nT, formatNumber } = useI18n();
  const money = (usd: number) => formatNumber(usd, { style: "currency", currency: "USD" });
  const url = `/admin/tenants/${encodeURIComponent(tenantId)}/sms-funding`;
  const [setup, setSetup] = useState<Setup | null>(null);
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [accountSid, setAccountSid] = useState("");
  const [authToken, setAuthToken] = useState("");
  const [serviceSid, setServiceSid] = useState("");
  const [policy, setPolicy] = useState<SMSFundingPolicy>({
    included_monthly_usd: 25,
    after_allowance: "pause",
    reservation_usd_per_segment: 0.02,
  });
  useEffect(() => {
    const controller = new AbortController();
    apiFetch<Setup>(url, { signal: controller.signal })
      .then((value) => {
        setSetup(value);
        if (value.policy) setPolicy(value.policy);
        if (value.credential) {
          setAccountSid(value.credential.account_sid);
          setServiceSid(value.credential.messaging_service_sid);
        }
      })
      .catch((failure) => {
        if (!controller.signal.aborted)
          setError(extractErrorMessage(failure, i18nT("Could not load texting setup.")));
      });
    return () => controller.abort();
  }, [url, i18nT]);

  const hasCredential = Boolean(setup?.credential);
  const credentialReady =
    /^AC[0-9a-fA-F]{32}$/.test(accountSid.trim()) &&
    /^MG[0-9a-fA-F]{32}$/.test(serviceSid.trim()) &&
    (hasCredential || authToken.trim().length >= 16);
  const steps = [
    i18nT("Prepare Twilio"),
    i18nT("Subaccount"),
    i18nT("Monthly amount"),
    i18nT("Review"),
  ];

  async function save(turnOff = false) {
    setBusy(true);
    setError(null);
    try {
      const credentialChanged =
        !hasCredential ||
        authToken.trim() !== "" ||
        accountSid.trim() !== setup?.credential?.account_sid ||
        serviceSid.trim() !== setup?.credential?.messaging_service_sid;
      const body = turnOff
        ? { policy: null }
        : {
            policy,
            credential: credentialChanged
              ? {
                  account_sid: accountSid.trim(),
                  messaging_service_sid: serviceSid.trim(),
                  ...(authToken.trim() ? { auth_token: authToken.trim() } : {}),
                }
              : undefined,
          };
      const result = await apiFetch<Setup>(url, { method: "PUT", body: JSON.stringify(body) });
      onSaved(result.policy);
      onClose();
    } catch (failure) {
      setError(extractErrorMessage(failure, i18nT("Could not save texting setup.")));
    } finally {
      setBusy(false);
    }
  }

  return (
    <ConfigurationWalkthrough
      open
      onOpenChange={(open) => !open && onClose()}
      title={i18nT("Lodge texting for {value0}", { value0: tenantName })}
      steps={steps}
      step={step}
      busy={busy || setup === null}
      error={error}
      canContinue={step !== 1 || credentialReady}
      onBack={() => setStep((current) => Math.max(0, current - 1))}
      onContinue={() => setStep((current) => current + 1)}
      onSubmit={() => void save()}
      submitLabel={i18nT("Turn on Lodge texting")}
    >
      {step === 0 && (
        <div className="space-y-3 text-sm">
          <p>
            {i18nT(
              "Lodge pays Twilio for this organization's texts. Each organization gets its own Twilio subaccount, because US carriers register the organization as the sender and replies are routed per sender.",
            )}
          </p>
          <a
            href="https://console.twilio.com/us1/account/manage-account/subaccounts"
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-primary hover:underline"
          >
            {i18nT("Open Twilio subaccounts")}
            <IconExternalLink className="h-3 w-3" aria-hidden />
          </a>
          <ol className="list-decimal space-y-1.5 pl-5">
            <li>{i18nT("Once for Lodge, not for each organization: in Lodge's Twilio account, open Trust Hub and create the Primary Business Profile with the business type ISV Reseller or Partner. Wait for Twilio to approve it.")}</li>
            <li>{i18nT("In Lodge's Twilio account, create a subaccount named after the organization.")}</li>
            <li>{i18nT("In that subaccount, buy a number. Create a messaging service under Messaging, then Services, and add the number to its Sender Pool.")}</li>
            <li>{i18nT("Under Messaging, then Regulatory Compliance, register the organization for US A2P 10DLC: a Low-Volume Standard brand, then a LOW_VOLUME campaign on that messaging service.")}</li>
            <li>{i18nT("STOP and START work by default. Advanced Opt-Out is optional. Opt-out handling cannot be turned off without Twilio Support.")}</li>
            <li>{i18nT("Keep the subaccount's Account SID, Auth Token, and the service SID ready for the next step.")}</li>
          </ol>
          {setup?.usage && (
            <p className="text-muted-foreground">
              {i18nT("This month: {used} used, {left} left.", {
                used: money(setup.usage.consumed_usd),
                left: money(setup.usage.remaining_usd),
              })}
            </p>
          )}
        </div>
      )}
      {step === 1 && (
        <div className="space-y-3 text-sm">
          <label className="block space-y-1">
            <span>{i18nT("Subaccount SID")}</span>
            <input
              className={input}
              value={accountSid}
              placeholder={i18nT("Starts with AC")}
              onChange={(event) => setAccountSid(event.target.value)}
            />
            <span className="text-xs text-muted-foreground">
              {i18nT("On the subaccount's Console home page, under Account Info. Starts with AC.")}
            </span>
          </label>
          <label className="block space-y-1">
            <span>{i18nT("Subaccount auth token")}</span>
            <input
              className={input}
              type="password"
              autoComplete="off"
              value={authToken}
              placeholder={hasCredential ? i18nT("Saved. Enter a new one to replace it.") : ""}
              onChange={(event) => setAuthToken(event.target.value)}
            />
            <span className="text-xs text-muted-foreground">
              {i18nT("Under Account Info, select Show next to Auth Token.")}
            </span>
          </label>
          <label className="block space-y-1">
            <span>{i18nT("Messaging service SID")}</span>
            <input
              className={input}
              value={serviceSid}
              placeholder={i18nT("Starts with MG")}
              onChange={(event) => setServiceSid(event.target.value)}
            />
            <span className="text-xs text-muted-foreground">
              {i18nT("Under Messaging, then Services. Starts with MG.")}
            </span>
          </label>
        </div>
      )}
      {step === 2 && (
        <div className="space-y-3 text-sm">
          <label className="block space-y-1">
            <span>{i18nT("Included each month (USD)")}</span>
            <input
              className={input}
              type="number"
              min={0}
              step="1"
              value={policy.included_monthly_usd}
              onChange={(event) =>
                setPolicy({ ...policy, included_monthly_usd: Math.max(0, Number(event.target.value)) })
              }
            />
          </label>
          <fieldset className="space-y-2">
            <legend>{i18nT("When the included amount is used up")}</legend>
            <label className="flex items-center gap-2">
              <input
                type="radio"
                checked={policy.after_allowance === "pause"}
                onChange={() => setPolicy({ ...policy, after_allowance: "pause" })}
              />
              {i18nT("Pause texting until next month")}
            </label>
            <label className="flex items-center gap-2">
              <input
                type="radio"
                checked={policy.after_allowance === "bill"}
                onChange={() => setPolicy({ ...policy, after_allowance: "bill" })}
              />
              {i18nT("Keep texting and bill the extra at Twilio's cost")}
            </label>
          </fieldset>
        </div>
      )}
      {step === 3 && (
        <div className="space-y-2 text-sm">
          <p>
            {i18nT("Texts send from messaging service {service} in subaccount {account}.", {
              service: serviceSid.trim(),
              account: accountSid.trim(),
            })}
          </p>
          <p>
            {policy.after_allowance === "pause"
              ? i18nT("Lodge pays up to {amount} a month, then texting pauses.", {
                  amount: money(policy.included_monthly_usd),
                })
              : i18nT("Lodge pays {amount} a month, and extra texts are billed at cost.", {
                  amount: money(policy.included_monthly_usd),
                })}
          </p>
          <p className="text-muted-foreground">
            {i18nT("The organization can now add a Lodge texting connection. No Twilio details are shared with them.")}
          </p>
          {setup?.policy && (
            <button
              className="text-xs text-destructive underline"
              disabled={busy}
              onClick={() => void save(true)}
            >
              {i18nT("Turn off Lodge texting")}
            </button>
          )}
        </div>
      )}
    </ConfigurationWalkthrough>
  );
}
