import { IconPlus, IconRefresh, IconX } from "@tabler/icons-react";
import { useEffect, useMemo, useState } from "react";
import { DataTable } from "@/components/admin/DataTable";
import { useAdminTenantTarget } from "@/hooks/useAdminTenantTarget";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useI18n } from "@/lib/i18n";
import { GuestAction, GuestInspector } from "./AdminGuestInspector";
import { GuestForm, type GuestOperation } from "./AdminGuestForms";
import {
  guestsApiForTenant,
  type GuestDetail,
  type GuestRow,
} from "./adminGuestsApi";

export function AdminGuests() {
  const { t } = useI18n();
  const { can } = useAdminCan();
  const {
    tenantId,
    setTenantId,
    tenants,
    error: tenantError,
  } = useAdminTenantTarget(null);
  const guestsApi = useMemo(() => guestsApiForTenant(tenantId), [tenantId]);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  const [list, setList] = useState<{ items: GuestRow[]; total: number }>({
    items: [],
    total: 0,
  });
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<GuestDetail | null>(null);
  const [operation, setOperation] = useState<GuestOperation | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const manage = can("tenant.user.manage");

  useEffect(() => {
    if (!tenantId) return;
    const controller = new AbortController();
    const timer = setTimeout(
      () => {
        setLoading(true);
        setError("");
        void guestsApi
          .list({ q: query, status, offset, limit: 50 }, controller.signal)
          .then((value) => {
            if (!controller.signal.aborted) setList(value);
          })
          .catch((cause: unknown) => {
            if (!controller.signal.aborted) setError(String(cause));
          })
          .finally(() => {
            if (!controller.signal.aborted) setLoading(false);
          });
      },
      query ? 200 : 0,
    );
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query, status, offset, revision, tenantId, guestsApi]);

  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    void guestsApi
      .get(selected, controller.signal)
      .then((value) => {
        if (!controller.signal.aborted) setDetail(value);
      })
      .catch((cause: unknown) => {
        if (!controller.signal.aborted) setError(String(cause));
      });
    return () => controller.abort();
  }, [selected, revision, guestsApi]);

  const refresh = () => setRevision((value) => value + 1);
  const open = (row: GuestRow) => {
    if (selected === row.id) return;
    setDetail(null);
    setSelected(row.id);
  };

  return (
    <div className="flex h-full min-h-0 min-w-0 flex-col">
      {(error || tenantError) && (
        <p role="alert" className="border-b px-3 py-2 text-xs text-destructive">
          {error || tenantError}
        </p>
      )}
      <div className="flex min-h-0 min-w-0 flex-1 flex-wrap">
        <div className="min-h-64 min-w-0 flex-1 basis-96">
          <DataTable
            rows={list.items}
            rowKey={(row) => row.id}
            loading={loading}
            search={{
              value: query,
              onChange: (value) => {
                setQuery(value);
                setOffset(0);
              },
              placeholder: t("Search guests"),
            }}
            pagination={{
              total: list.total,
              offset,
              limit: 50,
              onPageChange: setOffset,
            }}
            columns={[
              {
                key: "name",
                header: t("Guest"),
                cell: (row) => (
                  <button
                    className="text-left underline-offset-2 hover:underline focus-visible:underline"
                    onClick={() => open(row)}
                  >
                    <span className="block font-medium">
                      {row.display_name}
                    </span>
                    <span className="text-muted-foreground">
                      {row.email ?? t("No verified email")}
                    </span>
                  </button>
                ),
              },
              {
                key: "status",
                header: t("Status"),
                cell: (row) =>
                  row.status === "suspended"
                    ? t("Suspended")
                    : row.status === "invited"
                      ? t("Invited")
                      : t("Active"),
              },
              {
                key: "password",
                header: t("Password"),
                cell: (row) => (row.password_set ? t("Set") : t("Not set")),
              },
              {
                key: "links",
                header: t("Linked records"),
                cell: (row) => row.verified_links,
              },
              {
                key: "consent",
                header: t("Consent"),
                cell: (row) =>
                  !row.is_minor
                    ? "—"
                    : row.consent_active
                      ? t("Recorded")
                      : t("Required"),
              },
            ]}
            toolbar={
              <>
                <select
                  aria-label={t("Guest status")}
                  value={status}
                  onChange={(event) => {
                    setStatus(event.target.value);
                    setOffset(0);
                  }}
                  className="h-7 rounded border bg-background px-2"
                >
                  <option value="">{t("All statuses")}</option>
                  <option value="invited">{t("Invited")}</option>
                  <option value="active">{t("Active")}</option>
                  <option value="suspended">{t("Suspended")}</option>
                </select>
                {tenants.length > 0 && (
                  <select
                    aria-label={t("Tenant")}
                    value={tenantId}
                    className="h-7 max-w-44 rounded border bg-background px-2 text-xs"
                    onChange={(event) => {
                      setTenantId(event.target.value);
                      setSelected(null);
                      setDetail(null);
                      setOperation(null);
                      setOffset(0);
                      setList({ items: [], total: 0 });
                    }}
                  >
                    {tenants.map((tenant) => (
                      <option key={tenant.id} value={tenant.id}>
                        {tenant.name}
                      </option>
                    ))}
                  </select>
                )}
                <GuestAction label={t("Refresh guests")} onClick={refresh}>
                  <IconRefresh size={15} />
                </GuestAction>
                {manage && (
                  <GuestAction
                    label={t("Invite guest")}
                    onClick={() => setOperation("invite")}
                  >
                    <IconPlus size={15} />
                  </GuestAction>
                )}
              </>
            }
          />
        </div>
        {selected && (
          <aside className="flex max-h-full min-h-64 w-full min-w-0 flex-col border-l md:w-96">
            <div className="flex h-9 shrink-0 items-center justify-between border-b px-3 text-xs font-medium">
              <span className="truncate">
                {detail?.display_name ?? t("Guest details")}
              </span>
              <GuestAction
                label={t("Close guest details")}
                onClick={() => {
                  setSelected(null);
                  setDetail(null);
                }}
              >
                <IconX size={14} />
              </GuestAction>
            </div>
            {detail ? (
              <GuestInspector
                key={`${tenantId}:${detail.id}`}
                guestsApi={guestsApi}
                guest={detail}
                manage={manage}
                onOperation={setOperation}
                onSaved={(updated) => {
                  setDetail(updated);
                  refresh();
                }}
                onRemoved={() => {
                  setSelected(null);
                  setDetail(null);
                  refresh();
                }}
              />
            ) : (
              <p className="p-3 text-xs" role="status">
                {t("Loading guest")}
              </p>
            )}
          </aside>
        )}
      </div>
      {operation && (
        <GuestForm
          key={`${tenantId}:${operation}`}
          guestsApi={guestsApi}
          operation={operation}
          guest={detail}
          onClose={() => setOperation(null)}
          onSaved={(updated) => {
            setDetail(updated);
            setSelected(updated.id);
            setOperation(null);
            refresh();
          }}
        />
      )}
    </div>
  );
}
