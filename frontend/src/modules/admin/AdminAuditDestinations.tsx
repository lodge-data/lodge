import { toast } from "sonner";
import { IconBroadcast, IconPlus, IconRefresh } from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  AuditStreamingSummary,
  DestinationCard,
} from "./AdminAuditDestinationsCards";
import {
  DestinationForm,
  type AuditDestination,
  type DestinationFormState,
  emptyDestinationForm,
  formFromDestination,
} from "./AdminAuditDestinationsComponents";
import { ActionTooltip } from "./UserManagementComponents";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

interface TestResponse {
  ok: boolean;
  http_status: number | null;
  error: string | null;
}

function destinationPayload(form: DestinationFormState, isUpdate: boolean) {
  const event_filter =
    form.eventScopeMode === "all"
      ? null
      : form.eventScopeMode === "paused"
        ? []
        : form.eventFilter;
  const body: Record<string, unknown> = {
    name: form.name.trim(),
    url: form.url.trim(),
    kind: form.kind,
    enabled: form.enabled,
    event_filter,
  };

  if (!isUpdate || form.hmacSecret.trim()) {
    body.hmac_secret = form.hmacSecret;
  }

  const authHeaderName = form.authHeaderName.trim();
  const authHeaderValue = form.authHeaderValue.trim();
  if (form.clearAuthHeader) {
    body.auth_header_name = null;
    body.auth_header_value = "";
  } else if (authHeaderValue) {
    body.auth_header_name = authHeaderName || "Authorization";
    body.auth_header_value = authHeaderValue;
  } else if (isUpdate && form.existingAuthHeaderSet && authHeaderName) {
    body.auth_header_name = authHeaderName;
  }

  return body;
}

function validateForm(
  form: DestinationFormState,
  isUpdate: boolean,
): string | null {
  if (!form.name.trim()) return "Destination name is required.";
  if (!form.url.trim()) return "Receiver URL is required.";
  if (!isUpdate && form.hmacSecret.length < 16) {
    return "Signing secret must be at least 16 characters.";
  }
  if (form.hmacSecret && form.hmacSecret.length < 16) {
    return "New signing secret must be at least 16 characters.";
  }
  if (form.eventScopeMode === "selected" && form.eventFilter.length === 0) {
    return "Choose at least one audit category, or stream all audit events.";
  }
  if (form.authHeaderValue.trim() && !form.authHeaderName.trim()) {
    return "Auth header name is required when an auth value is set.";
  }
  return null;
}

export function AdminAuditDestinations() {
  const { t: i18nT } = useI18n();
  // Listing takes security.audit.read (the page's rule); every change takes
  // security.audit.manage.
  const { can, systemAdmin } = useAdminCan();
  const canManage = can("security.audit.manage");
  const confirm = useConfirm();
  const [destinations, setDestinations] = useState<AuditDestination[]>([]);
  const [form, setForm] = useState<DestinationFormState | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const sortedDestinations = useMemo(
    () =>
      [...destinations].sort((a, b) => {
        if (a.enabled !== b.enabled) return a.enabled ? -1 : 1;
        return a.name.localeCompare(b.name);
      }),
    [destinations],
  );

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<AuditDestination[]>(
        "/admin/audit-destinations",
      );
      setDestinations(data);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Failed to load"),
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const saveDestination = async () => {
    if (!form) return;
    const isUpdate = form.id !== null;
    const validationError = validateForm(form, isUpdate);
    if (validationError) {
      setError(validationError);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await apiFetch(
        isUpdate
          ? `/admin/audit-destinations/${form.id}`
          : "/admin/audit-destinations",
        {
          method: isUpdate ? "PATCH" : "POST",
          body: JSON.stringify(destinationPayload(form, isUpdate)),
        },
      );
      toast.success(
        isUpdate ? i18nT("Destination updated") : i18nT("Destination created"),
      );
      setForm(null);
      await load();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Save failed"),
      );
    } finally {
      setSaving(false);
    }
  };

  const toggleEnabled = async (dest: AuditDestination) => {
    try {
      await apiFetch(`/admin/audit-destinations/${dest.id}`, {
        method: "PATCH",
        body: JSON.stringify({ enabled: !dest.enabled }),
      });
      await load();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Update failed"),
      );
    }
  };

  const deleteDestination = async (dest: AuditDestination) => {
    if (
      !(await confirm({
        title: defineText('Delete destination "{value0}"?', {
          value0: dest.name,
        }),
        description: defineText(
          "Audit events will stop streaming to {value0}.",
          { value0: dest.url },
        ),
      }))
    ) {
      return;
    }
    try {
      await apiFetch(`/admin/audit-destinations/${dest.id}`, {
        method: "DELETE",
      });
      await load();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Delete failed"),
      );
    }
  };

  const testDestination = async (dest: AuditDestination) => {
    setTesting(dest.id);
    setError(null);
    try {
      const result = await apiFetch<TestResponse>(
        `/admin/audit-destinations/${dest.id}/test`,
        { method: "POST" },
      );
      if (result.ok) {
        toast.success(
          i18nT("Test payload delivered. HTTP {value0}.", {
            value0: result.http_status,
          }),
        );
      } else {
        toast.error(
          i18nT("Delivery failed. {value0}{value1}", {
            value0: result.http_status
              ? i18nT("HTTP {status}. ", { status: result.http_status })
              : "",
            value1: result.error ?? "",
          }),
        );
      }
      await load();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Test failed"),
      );
    } finally {
      setTesting(null);
    }
  };

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconBroadcast className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Audit Streaming")}
          </h1>
        </div>
        <div className="flex items-center gap-2">
          {canManage && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => setForm(emptyDestinationForm())}
            >
              <IconPlus className="mr-1 h-3.5 w-3.5" />
              {i18nT("Add destination")}
            </Button>
          )}
          <ActionTooltip label={defineSourceText("Refresh destinations")}>
            <Button
              size="icon"
              variant="outline"
              onClick={load}
              disabled={loading}
              aria-label={i18nT("Refresh destinations")}
            >
              <IconRefresh
                className={`h-4 w-4 ${loading ? "animate-spin" : ""}`}
              />
            </Button>
          </ActionTooltip>
        </div>
      </div>
      <Separator />

      <AuditStreamingSummary destinations={destinations} />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      {form ? (
        <DestinationForm
          form={form}
          saving={saving}
          onChange={setForm}
          onCancel={() => setForm(null)}
          onSave={saveDestination}
        />
      ) : null}

      <div className="flex-1 overflow-y-auto p-3">
        {sortedDestinations.length === 0 ? (
          <div className="rounded border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
            {loading
              ? i18nT("Loading audit destinations...")
              : i18nT(
                  "No audit destinations configured. Add a SIEM or webhook receiver to prove audit events leave Lodge.",
                )}
          </div>
        ) : (
          <div className="grid gap-3">
            {sortedDestinations.map((destination) => (
              <DestinationCard
                key={destination.id}
                destination={destination}
                testing={testing === destination.id}
                onEdit={(next) => setForm(formFromDestination(next))}
                onTest={testDestination}
                onToggle={toggleEnabled}
                onDelete={deleteDestination}
                canManage={
                  canManage && (systemAdmin || destination.tenant_id !== null)
                }
              />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
