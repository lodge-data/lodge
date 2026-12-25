import {
  IconCopy,
  IconGlobe,
  IconLoader2,
  IconRefresh,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { ToggleChip } from "@/components/ui/chip";
import { EmptyState } from "@/components/ui/empty-state";
import { Field, inputClass } from "@/components/ui/field";
import { IconAction } from "@/components/ui/icon-action";
import { Detail, PageHeader } from "@/components/ui/page-header";
import { Pill } from "@/components/ui/pill";
import { RowRemoveAction } from "@/components/ui/row-actions";
import { ErrorNote, Section } from "@/components/ui/section";
import { SkeletonRows } from "@/components/ui/skeleton-patterns";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useAdminTenantTarget } from "@/hooks/useAdminTenantTarget";
import { formatDateTime } from "@/lib/format";
import { defineSourceText, defineText, useI18n } from "@/lib/i18n";
import { useConfirm } from "@/providers/ConfirmProvider";
import { DomainLandings, type LandingApp } from "./AdminDomainLandings";

export interface CustomDomain {
  id: string;
  domain: string;
  verification_status: "pending" | "verified" | "failed";
  verification_token: string;
  verification_record_name: string;
  routing_target: string | null;
  verified_at: string | null;
  last_checked_at: string | null;
  last_error: string | null;
  use_for_links: boolean;
  created_at: string;
}

type Translate = ReturnType<typeof useI18n>["t"];

async function copyValue(value: string, i18nT: Translate) {
  try {
    await navigator.clipboard.writeText(value);
    toast.success(i18nT("Copied"));
  } catch {
    toast.error(i18nT("Copy failed"));
  }
}

/** The admin target tenant every call on this page is scoped to. */
function tenantHeaders(tenantId: string): Record<string, string> {
  return { "X-Tenant-Id": tenantId };
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

/** One DNS record the tenant publishes, with its value ready to copy. */
function DnsRecord({
  type,
  name,
  value,
}: {
  type: string;
  name: string;
  value: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="grid min-w-0 grid-cols-[3.5rem_minmax(0,1fr)_minmax(0,1.4fr)_auto] items-center gap-2 text-meta">
      <span className="font-medium text-muted-foreground">{type}</span>
      <code
        className="truncate rounded bg-muted px-1.5 py-0.5 font-mono text-caption"
        title={name}
      >
        {name}
      </code>
      <code
        className="truncate rounded bg-muted px-1.5 py-0.5 font-mono text-caption"
        title={value}
      >
        {value}
      </code>
      <IconAction
        label={i18nT("Copy {value0}", { value0: type })}
        size="compact"
        onClick={() => copyValue(value, i18nT)}
      >
        <IconCopy size={14} />
      </IconAction>
    </div>
  );
}

function statusPill(item: CustomDomain, i18nT: Translate) {
  if (item.verification_status === "verified") {
    return <Pill tone="good">{i18nT("Verified")}</Pill>;
  }
  if (item.verification_status === "failed") {
    return <Pill tone="danger">{i18nT("Verification failed")}</Pill>;
  }
  return <Pill tone="warn">{i18nT("Waiting for DNS")}</Pill>;
}

/** Which app each path of a verified domain opens. */
function DomainCard({
  item,
  tenantId,
  canWrite,
  canManageLinks,
  apps,
  onChanged,
}: {
  item: CustomDomain;
  tenantId: string;
  canWrite: boolean;
  /** Emailed links carry sign-in secrets: choosing their domain is user management. */
  canManageLinks: boolean;
  apps: LandingApp[] | null;
  onChanged: () => void;
}) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [verifying, setVerifying] = useState(false);
  const [savingLinks, setSavingLinks] = useState(false);
  const verified = item.verification_status === "verified";
  const headers = tenantHeaders(tenantId);

  async function verify() {
    setVerifying(true);
    try {
      const row = await apiFetch<CustomDomain>(
        `/admin/tenant/domains/${item.id}/verify`,
        { method: "POST", headers },
      );
      if (row?.verification_status === "verified") {
        toast.success(i18nT("{value0} is verified", { value0: item.domain }));
      } else {
        toast.error(
          i18nT("The TXT record for {value0} was not found yet", {
            value0: item.domain,
          }),
        );
      }
      onChanged();
    } catch (error: unknown) {
      toast.error(errorMessage(error, i18nT("Verification failed")));
    } finally {
      setVerifying(false);
    }
  }

  async function setEmailLinks(enabled: boolean) {
    setSavingLinks(true);
    try {
      await apiFetch(`/admin/tenant/domains/${item.id}/email-links`, {
        method: "PUT",
        headers,
        body: JSON.stringify({ enabled }),
      });
      onChanged();
    } catch (error: unknown) {
      toast.error(errorMessage(error, i18nT("Failed to update email links")));
    } finally {
      setSavingLinks(false);
    }
  }

  async function remove() {
    const ok = await confirm({
      title: defineText("Remove {value0}?", { value0: item.domain }),
      description: i18nT(
        "People who open Lodge at this hostname will no longer reach this organization.",
      ),
      confirmLabel: i18nT("Remove"),
    });
    if (!ok) return;
    try {
      await apiFetch(`/admin/tenant/domains/${item.id}`, {
        method: "DELETE",
        headers,
      });
      toast.success(i18nT("Removed {value0}", { value0: item.domain }));
      onChanged();
    } catch (error: unknown) {
      toast.error(errorMessage(error, i18nT("Failed to remove domain")));
    }
  }

  return (
    <Section
      title={<span className="font-mono">{item.domain}</span>}
      description={
        verified && item.verified_at
          ? i18nT("Verified {value0}", {
              value0: formatDateTime(item.verified_at),
            })
          : i18nT("Added {value0}", { value0: formatDateTime(item.created_at) })
      }
      actions={
        <div className="group/row flex items-center gap-1.5">
          {statusPill(item, i18nT)}
          {canWrite && (
            <RowRemoveAction
              label={i18nT("Remove {value0}", { value0: item.domain })}
              onClick={remove}
            />
          )}
        </div>
      }
    >
      <div className="flex flex-col gap-4">
        <div className="flex flex-col gap-2">
          <p className="text-label font-medium">{i18nT("DNS records")}</p>
          <p className="text-caption text-muted-foreground">
            {i18nT(
              "Publish both records with your DNS provider. The TXT record proves you control the domain. The CNAME sends its traffic to Lodge, which then issues its certificate.",
            )}
          </p>
          <DnsRecord
            type="TXT"
            name={item.verification_record_name}
            value={item.verification_token}
          />
          {item.routing_target ? (
            <DnsRecord
              type="CNAME"
              name={item.domain}
              value={item.routing_target}
            />
          ) : (
            <ErrorNote>
              {i18nT(
                "This deployment has no public address configured, so the CNAME target is unknown. Ask your Lodge operator for it.",
              )}
            </ErrorNote>
          )}
          {verified && item.last_error === "RecheckFailed" && (
            <ErrorNote>
              {i18nT(
                "The TXT record was missing at the last daily check. Put it back: if it is still missing at the next check, this domain stops working.",
              )}
            </ErrorNote>
          )}
          {item.verification_status === "failed" && item.last_error && (
            <ErrorNote>
              {i18nT("The last check failed ({value0}).", {
                value0: item.last_error,
              })}
            </ErrorNote>
          )}
          {canWrite && (
            <div>
              <Button
                size="sm"
                variant="outline"
                onClick={verify}
                disabled={verifying}
              >
                {verifying && (
                  <IconLoader2 size={14} className="animate-spin" />
                )}
                {verified ? i18nT("Check again") : i18nT("Verify")}
              </Button>
            </div>
          )}
        </div>
        {verified && (
          <DomainLandings
            item={item}
            tenantId={tenantId}
            canWrite={canWrite}
            apps={apps}
          />
        )}
        {verified && (
          <div className="flex flex-col gap-1.5">
            <p className="text-label font-medium">{i18nT("Emailed links")}</p>
            <p className="text-caption text-muted-foreground">
              {i18nT(
                "Invitations and guest sign-in emails link to this domain instead of the Lodge address. Turn this on once the domain opens over HTTPS.",
              )}
            </p>
            <div>
              <ToggleChip
                pressed={item.use_for_links}
                disabled={!canManageLinks || savingLinks}
                onToggle={() => setEmailLinks(!item.use_for_links)}
              >
                {i18nT("Use for emailed links")}
              </ToggleChip>
            </div>
          </div>
        )}
      </div>
    </Section>
  );
}

export function AdminCustomDomains() {
  const { t: i18nT } = useI18n();
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedTenantId = searchParams.get("tenant_id");
  const {
    tenants,
    tenantId,
    setTenantId,
    error: tenantsError,
  } = useAdminTenantTarget(requestedTenantId);
  // Reading takes tenant.settings.read (the route rule); binding,
  // verifying and unbinding hostnames take tenant.settings.write.
  const { can, systemAdmin } = useAdminCan();
  const canWrite = systemAdmin || can("tenant.settings.write");
  const canManageLinks = systemAdmin || can("tenant.user.manage");
  const [items, setItems] = useState<CustomDomain[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [hostname, setHostname] = useState("");
  const [adding, setAdding] = useState(false);
  const [apps, setApps] = useState<LandingApp[] | null>(null);

  const load = useCallback(async () => {
    if (!tenantId) return;
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<CustomDomain[]>("/admin/tenant/domains", {
        headers: tenantHeaders(tenantId),
      });
      setItems(data ?? []);
      const published = await apiFetch<LandingApp[]>(
        "/admin/tenant/domains/landing-apps",
        {
          headers: tenantHeaders(tenantId),
        },
      );
      setApps(published ?? []);
    } catch (e: unknown) {
      setError(errorMessage(e, defineSourceText("Failed to load domains")));
    } finally {
      setLoading(false);
    }
  }, [tenantId]);

  useEffect(() => {
    if (tenantId) load();
  }, [tenantId, load]);

  async function handleAdd() {
    const value = hostname.trim();
    if (!value || !tenantId) return;
    setAdding(true);
    try {
      await apiFetch("/admin/tenant/domains", {
        method: "POST",
        headers: tenantHeaders(tenantId),
        body: JSON.stringify({ domain: value }),
      });
      toast.success(i18nT("Added {value0}", { value0: value }));
      setHostname("");
      load();
    } catch (e: unknown) {
      toast.error(errorMessage(e, i18nT("Failed to add domain")));
    } finally {
      setAdding(false);
    }
  }

  return (
    <Detail>
      <PageHeader
        level={1}
        title={i18nT("Custom domains")}
        description={i18nT(
          "Serve Lodge at your organization's own hostname, such as app.yourcompany.com. People sign in there with your branding, and only members of this organization can use it.",
        )}
        actions={
          <IconAction
            label={i18nT("Refresh")}
            onClick={load}
            disabled={loading}
          >
            <IconRefresh size={16} className={loading ? "animate-spin" : ""} />
          </IconAction>
        }
      />
      {tenants.length > 1 && (
        <Field label={i18nT("Organization")} className="max-w-xs">
          <select
            className={inputClass}
            value={tenantId}
            onChange={(e) => {
              setTenantId(e.target.value);
              setSearchParams({ tenant_id: e.target.value });
            }}
          >
            {tenants.map((tenant) => (
              <option key={tenant.id} value={tenant.id}>
                {tenant.name}
              </option>
            ))}
          </select>
        </Field>
      )}
      <ErrorNote>{error ?? tenantsError}</ErrorNote>
      {!tenantId ? (
        <EmptyState
          icon={IconGlobe}
          title={i18nT("No organizations yet")}
          description={i18nT(
            "Create an organization on the Tenants page first.",
          )}
        />
      ) : (
        <>
          {canWrite && (
            <Section title={i18nT("Add a domain")}>
              <div className="flex items-end gap-2">
                <Field label={i18nT("Hostname")} className="flex-1">
                  <input
                    className={inputClass}
                    placeholder={i18nT("app.yourcompany.com")}
                    value={hostname}
                    onChange={(e) => setHostname(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && handleAdd()}
                  />
                </Field>
                <Button
                  size="sm"
                  onClick={handleAdd}
                  disabled={adding || !hostname.trim()}
                >
                  {adding && <IconLoader2 size={14} className="animate-spin" />}
                  {i18nT("Add")}
                </Button>
              </div>
            </Section>
          )}
          {items === null ? (
            <SkeletonRows label={i18nT("Loading domains")} />
          ) : items.length === 0 ? (
            <EmptyState
              icon={IconGlobe}
              title={i18nT("No custom domains")}
              description={i18nT(
                "Add a hostname you control. You will publish two DNS records for it.",
              )}
            />
          ) : (
            items.map((item) => (
              <DomainCard
                key={item.id}
                item={item}
                tenantId={tenantId}
                canWrite={canWrite}
                canManageLinks={canManageLinks}
                apps={apps}
                onChanged={load}
              />
            ))
          )}
        </>
      )}
    </Detail>
  );
}
