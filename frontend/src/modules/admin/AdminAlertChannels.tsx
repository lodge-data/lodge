import {
  IconBell,
  IconCheck,
  IconEdit,
  IconLoader2,
  IconPlayerPlay,
  IconPlus,
  IconRefresh,
  IconTrash,
  IconX,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import {
  DataTable,
  type DataTableColumn,
  type DataTableSortDirection,
} from "@/components/admin/DataTable";
import { Button } from "@/components/ui/button";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  ActionTooltip,
  ChannelCell,
  ChannelDialog,
  DeliveryCell,
  Metric,
  RowAction,
  SeverityBadge,
  deliveryOk,
  draftFromChannel,
  sortValue,
} from "./AdminAlertChannelsComponents";
import { AdminPageHeader } from "./adminUxControls";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

export type Severity = "info" | "warning" | "critical";

export interface AlertDelivery {
  id: string;
  channel_id: string;
  fingerprint: string;
  severity: Severity;
  sent_at: string | null;
  status_code: number | null;
  error: string | null;
  created_at: string;
}

export interface AlertChannel {
  id: string;
  name: string;
  url: string;
  enabled: boolean;
  min_severity: Severity;
  auth_header_name: string | null;
  has_auth_token: boolean;
  description: string | null;
  created_at: string;
  updated_at: string;
  last_delivery: AlertDelivery | null;
}

export interface Draft {
  id?: string;
  name: string;
  url: string;
  description: string;
  minSeverity: Severity;
  authToken: string;
  authHeaderName: string;
}

const emptyDraft: Draft = {
  name: "",
  url: "",
  description: "",
  minSeverity: "critical",
  authToken: "",
  authHeaderName: "Authorization",
};

async function listChannels(): Promise<AlertChannel[]> {
  const res = await apiFetch<{ channels: AlertChannel[] }>(
    "/admin/alert-channels",
  );
  return res.channels;
}

export function AdminAlertChannels() {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [channels, setChannels] = useState<AlertChannel[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [testing, setTesting] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<{
    key: string;
    direction: DataTableSortDirection;
  }>({ key: "name", direction: "asc" });

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setChannels(await listChannels());
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : defineSourceText("Failed to load channels"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const active = channels.filter((channel) => channel.enabled);
  const successful = active.filter((channel) =>
    deliveryOk(channel.last_delivery),
  );
  const failed = active.filter(
    (channel) => channel.last_delivery && !deliveryOk(channel.last_delivery),
  );
  const answer =
    active.length === 0
      ? "No alert route is enabled"
      : successful.length > 0
        ? "Alerts have a tested route"
        : "Alert routes need a test";

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    const rows = q
      ? channels.filter((channel) =>
          [
            channel.name,
            channel.description ?? "",
            channel.url,
            channel.min_severity,
          ]
            .join(" ")
            .toLowerCase()
            .includes(q),
        )
      : [...channels];
    rows.sort((a, b) => {
      const left = sortValue(a, sort.key);
      const right = sortValue(b, sort.key);
      const cmp = left.localeCompare(right);
      return sort.direction === "asc" ? cmp : -cmp;
    });
    return rows;
  }, [channels, search, sort]);

  async function saveDraft(e: React.FormEvent) {
    e.preventDefault();
    if (!draft) return;
    setSaving(true);
    try {
      const body: Record<string, unknown> = {
        name: draft.name,
        url: draft.url,
        min_severity: draft.minSeverity,
        description: draft.description || null,
        auth_header_name: draft.authHeaderName || "Authorization",
      };
      if (draft.authToken) {
        body.auth_token = draft.authToken;
      }
      if (draft.id) {
        await apiFetch(`/admin/alert-channels/${draft.id}`, {
          method: "PATCH",
          body: JSON.stringify(body),
        });
        toast.success(i18nT("Alert channel updated"));
      } else {
        await apiFetch("/admin/alert-channels", {
          method: "POST",
          body: JSON.stringify({ ...body, enabled: true }),
        });
        toast.success(i18nT("Alert channel created"));
      }
      setDraft(null);
      load();
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Save failed"));
    } finally {
      setSaving(false);
    }
  }

  async function toggleChannel(channel: AlertChannel) {
    try {
      await apiFetch(`/admin/alert-channels/${channel.id}`, {
        method: "PATCH",
        body: JSON.stringify({ enabled: !channel.enabled }),
      });
      setChannels((prev) =>
        prev.map((row) =>
          row.id === channel.id ? { ...row, enabled: !row.enabled } : row,
        ),
      );
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Update failed"));
    }
  }

  async function testChannel(channel: AlertChannel) {
    setTesting(channel.id);
    try {
      await apiFetch(`/admin/alert-channels/${channel.id}/test`, {
        method: "POST",
      });
      toast.success(i18nT("Test alert sent"));
      load();
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Test failed"));
    } finally {
      setTesting(null);
    }
  }

  async function deleteChannel(channel: AlertChannel) {
    const ok = await confirm({
      title: i18nT("Delete alert channel"),
      description: defineText(
        'Delete "{value0}"? Alerts will no longer route there.',
        { value0: channel.name },
      ),
      confirmLabel: i18nT("Delete"),
    });
    if (!ok) return;
    setDeleting(channel.id);
    try {
      await apiFetch(`/admin/alert-channels/${channel.id}`, {
        method: "DELETE",
      });
      setChannels((prev) => prev.filter((row) => row.id !== channel.id));
      toast.success(i18nT("Alert channel deleted"));
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Delete failed"));
    } finally {
      setDeleting(null);
    }
  }

  const columns: DataTableColumn<AlertChannel>[] = [
    {
      key: "name",
      header: defineSourceText("Channel"),
      sortable: true,
      cell: (channel) => <ChannelCell channel={channel} />,
    },
    {
      key: "status",
      header: defineSourceText("Delivery"),
      sortable: true,
      cell: (channel) => <DeliveryCell channel={channel} />,
    },
    {
      key: "severity",
      header: defineSourceText("Receives"),
      sortable: true,
      cell: (channel) => <SeverityBadge severity={channel.min_severity} />,
    },
  ];

  return (
    <div className="flex h-full flex-col gap-4 p-4">
      <AdminPageHeader
        icon={<IconBell />}
        title={i18nT("Alert channels")}
        description={defineSourceText("{value0}. Send a test alert before relying on a route for recovery, scheduler, or probe failures.", { value0: answer })}
        actions={
          <>
            <ActionTooltip label={defineSourceText("Refresh")}>
              <Button variant="outline" size="icon" onClick={load}>
                <IconRefresh size={16} />
              </Button>
            </ActionTooltip>
            <Button onClick={() => setDraft(emptyDraft)}>
              <IconPlus size={16} className="mr-1" />
              {i18nT("New channel")}
            </Button>
          </>
        }
      />

      <div className="grid gap-2 md:grid-cols-4">
        <Metric label={defineSourceText("Enabled routes")} value={active.length} />
        <Metric label={defineSourceText("Tested routes")} value={successful.length} />
        <Metric label={defineSourceText("Needs attention")} value={failed.length} tone="bad" />
        <Metric label={defineSourceText("Disabled")} value={channels.length - active.length} />
      </div>

      {error && (
        <div className="rounded border border-destructive p-3 text-sm text-destructive">
          {error}
        </div>
      )}

      <div className="min-h-0 flex-1 rounded border bg-card">
        <DataTable
          rows={filtered}
          columns={columns}
          rowKey={(channel) => channel.id}
          loading={loading}
          emptyState="No alert channels configured."
          search={{
            value: search,
            onChange: setSearch,
            placeholder: i18nT("Search channels..."),
          }}
          sort={{ value: sort, onChange: setSort }}
          rowActions={(channel) => (
            <div className="flex justify-end gap-1">
              <RowAction label={defineSourceText("Send test alert")}>
                <Button
                  size="icon"
                  variant="ghost"
                  disabled={!channel.enabled || testing === channel.id}
                  onClick={() => testChannel(channel)}
                >
                  {testing === channel.id ? (
                    <IconLoader2 size={15} className="animate-spin" />
                  ) : (
                    <IconPlayerPlay size={15} />
                  )}
                </Button>
              </RowAction>
              <RowAction label={defineSourceText("Edit channel")}>
                <Button
                  size="icon"
                  variant="ghost"
                  onClick={() => setDraft(draftFromChannel(channel))}
                >
                  <IconEdit size={15} />
                </Button>
              </RowAction>
              <RowAction
                label={channel.enabled ? defineSourceText("Disable channel") : defineSourceText("Enable channel")}
              >
                <Button
                  size="icon"
                  variant="ghost"
                  onClick={() => toggleChannel(channel)}
                >
                  {channel.enabled ? (
                    <IconX size={15} />
                  ) : (
                    <IconCheck size={15} />
                  )}
                </Button>
              </RowAction>
              <RowAction label={defineSourceText("Delete channel")}>
                <Button
                  size="icon"
                  variant="ghost"
                  className="text-destructive"
                  disabled={deleting === channel.id}
                  onClick={() => deleteChannel(channel)}
                >
                  {deleting === channel.id ? (
                    <IconLoader2 size={15} className="animate-spin" />
                  ) : (
                    <IconTrash size={15} />
                  )}
                </Button>
              </RowAction>
            </div>
          )}
        />
      </div>

      <ChannelDialog
        draft={draft}
        saving={saving}
        onChange={setDraft}
        onClose={() => setDraft(null)}
        onSubmit={saveDraft}
      />
    </div>
  );
}
