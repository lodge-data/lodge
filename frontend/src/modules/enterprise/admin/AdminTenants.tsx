import {
  IconBrush,
  IconBuilding,
  IconDownload,
  IconFingerprint,
  IconGlobe,
  IconKey,
  IconPlayerPause,
  IconPlayerPlay,
  IconPlus,
  IconRefresh,
  IconSettings,
  IconTrash,
} from "@tabler/icons-react";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactElement,
} from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { formatDateTime } from "@/lib/format";
import { AdminTenantSecretsDialog } from "@/modules/enterprise/admin/AdminTenantSecretsDialog";
import { AdminTenantSettingsDialog } from "@/modules/enterprise/admin/AdminTenantSettingsDialog";
import { useConfirm } from "@/providers/ConfirmProvider";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

/** Admin UI for the tenants table.
 *
 * The backend ships a full status state machine — active <-> suspended
 * with delete as a terminal soft-delete that releases name + slug for reuse via
 * the partial unique indexes. The page shows every state without requiring the
 * admin to hand-edit URL flags: suspended rows are surfaced at the top of the
 * list with a yellow chip; deleted rows only appear when the "Show deleted"
 * toggle is on (matches the backend's ``include_deleted=`` default-off posture
 * so the casual list view doesn't double as a soft-delete graveyard).
 *
 * Description is stored under settings_json.description per the model — the
 * UI flattens it into a top-level field on the create / patch forms because
 * that's the one settings key with universal meaning, and surfacing arbitrary
 * settings_json keys here would invite admins to hand-edit arbitrary JSON
 * (which 15.4 covers properly with a typed settings panel). */
interface Tenant {
  id: string;
  name: string;
  slug: string;
  display_name: string | null;
  status: "active" | "suspended" | "deleted";
  settings_json: Record<string, unknown> & { description?: string };
  created_at: string;
  updated_at: string;
  deleted_at: string | null;
}

const SLUG_RE = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;

function StatusChip({ status }: { status: Tenant["status"] }): ReactElement {
  const { t: i18nT } = useI18n();
  switch (status) {
    case "active":
      return (
        <span className="rounded bg-emerald-500/10 px-1.5 py-0.5 text-caption uppercase text-emerald-500">
          {i18nT("active")}
        </span>
      );
    case "suspended":
      return (
        <span className="rounded bg-amber-500/10 px-1.5 py-0.5 text-caption uppercase text-amber-500">
          {i18nT("suspended")}
        </span>
      );
    case "deleted":
      return (
        <span className="rounded bg-muted px-1.5 py-0.5 text-caption uppercase text-muted-foreground">
          {i18nT("deleted")}
        </span>
      );
  }
}

export function AdminTenants() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [tenants, setTenants] = useState<Tenant[]>([]);
  const [includeDeleted, setIncludeDeleted] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Create form state
  const [newName, setNewName] = useState("");
  const [newSlug, setNewSlug] = useState("");
  const [newDisplayName, setNewDisplayName] = useState("");
  const [newDescription, setNewDescription] = useState("");
  const [creating, setCreating] = useState(false);

  // Per-row edit state — at most one row in edit mode at a time.
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [editDisplayName, setEditDisplayName] = useState("");
  const [editDescription, setEditDescription] = useState("");
  const [savingEdit, setSavingEdit] = useState(false);

  // Settings dialog state — at most one tenant's settings open at a time.
  const [settingsTenant, setSettingsTenant] = useState<Tenant | null>(null);
  // Secrets dialog state — same single-open-at-a-time pattern.
  const [secretsTenant, setSecretsTenant] = useState<Tenant | null>(null);

  // Per-row pending state so a double-click on suspend / restore / delete
  // can't fire concurrent requests against the same tenant.
  const [mutatingIds, setMutatingIds] = useState<Set<string>>(new Set());
  const setMutating = (id: string, on: boolean) =>
    setMutatingIds((prev) => {
      const next = new Set(prev);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });

  // Generation counter for ``load()`` — when a mutation fires ``load()``
  // and the user simultaneously toggles ``includeDeleted``, two GETs land
  // in-flight against different filters. Without this guard the slower
  // response wins and the user sees stale data (e.g. toggle ON but
  // deleted rows missing because the older include_deleted=false response
  // arrived second). Each ``load`` call increments the counter; only the
  // most recent caller is allowed to commit state.
  const loadGenRef = useRef(0);

  const load = useCallback(async () => {
    const gen = ++loadGenRef.current;
    setLoading(true);
    setError(null);
    try {
      const rows = await apiFetch<Tenant[]>(
        `/admin/tenants?include_deleted=${includeDeleted}&limit=500`,
      );
      if (gen === loadGenRef.current) setTenants(rows);
    } catch (err) {
      if (gen === loadGenRef.current) {
        setError(err instanceof Error ? err.message : defineSourceText("Failed to load"));
      }
    } finally {
      if (gen === loadGenRef.current) setLoading(false);
    }
  }, [includeDeleted]);

  useEffect(() => {
    load();
  }, [load]);

  const create = async () => {
    const name = newName.trim();
    const slug = newSlug.trim().toLowerCase();
    if (!name) {
      toast.error(i18nT("Tenant name is required"));
      return;
    }
    if (!SLUG_RE.test(slug)) {
      // Mirror the backend's RFC-1123 DNS-label-safe regex client-side so
      // typing "Foo Bar" doesn't round-trip through a 422 before the user
      // gets feedback. Backend re-validates regardless.
      toast.error(
        i18nT(
          "Slug must be lowercase alphanumeric + hyphens, start/end alphanumeric, max 63 chars",
        ),
      );
      return;
    }
    setCreating(true);
    try {
      const body: Record<string, unknown> = {
        name,
        slug,
        display_name: newDisplayName.trim() || null,
      };
      const description = newDescription.trim();
      // Backend treats ``settings`` as whole-object replace, not merge. A
      // brand-new tenant has no prior settings, so sending just
      // ``{ description }`` is correct here. Any future PATCH caller (e.g.
      // quotas / branding) MUST spread the existing
      // ``t.settings_json`` first or it will silently drop the description
      // — see ``saveEdit`` for the reference pattern.
      if (description) body.settings = { description };
      await apiFetch<Tenant>("/admin/tenants", {
        method: "POST",
        body: JSON.stringify(body),
      });
      setNewName("");
      setNewSlug("");
      setNewDisplayName("");
      setNewDescription("");
      load();
      toast.success(i18nT('Tenant "{value0}" created', { value0: name }));
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Create failed"));
    } finally {
      setCreating(false);
    }
  };

  const startEdit = (t: Tenant) => {
    setEditingId(t.id);
    setEditName(t.name);
    setEditDisplayName(t.display_name ?? "");
    setEditDescription(t.settings_json?.description ?? "");
  };

  const cancelEdit = () => {
    setEditingId(null);
    setEditName("");
    setEditDisplayName("");
    setEditDescription("");
  };

  const saveEdit = async (t: Tenant) => {
    const name = editName.trim();
    if (!name) {
      toast.error(i18nT("Name is required"));
      return;
    }
    setSavingEdit(true);
    try {
      // Merge the new description into existing settings_json so other
      // keys (15.4 will add quotas / branding / etc) aren't clobbered.
      const settings = { ...(t.settings_json ?? {}) };
      const description = editDescription.trim();
      if (description) settings.description = description;
      else delete settings.description;
      await apiFetch<Tenant>(`/admin/tenants/${encodeURIComponent(t.id)}`, {
        method: "PATCH",
        body: JSON.stringify({
          name,
          display_name: editDisplayName.trim() || null,
          settings,
        }),
      });
      cancelEdit();
      load();
      toast.success(i18nT("Updated"));
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Update failed"));
    } finally {
      setSavingEdit(false);
    }
  };

  const flipStatus = async (
    t: Tenant,
    op: "suspend" | "restore" | "delete",
  ) => {
    const verbs = {
      suspend: {
        title: defineText('Suspend "{value0}"?', { value0: t.name }),
        label: i18nT("Suspend"),
      },
      restore: {
        title: defineText('Restore "{value0}" to active?', { value0: t.name }),
        label: i18nT("Restore"),
      },
      delete: {
        title: defineText('Delete "{value0}"?', { value0: t.name }),
        label: i18nT("Delete"),
      },
    } as const;
    const description =
      op === "delete"
        ? defineSourceText("Soft-delete: the tenant row stays for audit but the name and slug become reusable. This action cannot be reversed (a deleted tenant can't be restored).")
        : op === "suspend"
          ? defineSourceText("Sign-ins and tenant-scoped writes will be blocked. Reversible via restore.")
          : defineSourceText("Restores the tenant to active. Sign-ins resume.");
    // Mark the row mutating BEFORE awaiting confirm so the row's other
    // status-flip buttons disable for the entire confirm-then-execute
    // window. Without this guard a second click on a sibling button (e.g.
    // Suspend then Delete) re-opens the confirm dialog mid-flight, the
    // first flipStatus's confirm resolves false and silently no-ops, and
    // the user thinks they fired one action when they fired two.
    setMutating(t.id, true);
    try {
      if (
        !(await confirm({
          title: verbs[op].title,
          description,
          confirmLabel: verbs[op].label,
          variant: op === "delete" ? "destructive" : "default",
          // Tenant deletion takes the entire org with it; require the
          // operator to type the tenant name to gate fat-finger
          // mistakes, same pattern as project deletion.
          requireText: op === "delete" ? t.name : undefined,
        }))
      )
        return;
      const idPath = encodeURIComponent(t.id);
      const path =
        op === "delete"
          ? `/admin/tenants/${idPath}`
          : `/admin/tenants/${idPath}/${op}`;
      const init: RequestInit =
        op === "delete" ? { method: "DELETE" } : { method: "POST" };
      await apiFetch<Tenant>(path, init);
      load();
      toast.success(
        op === "delete"
          ? i18nT("Tenant deleted")
          : i18nT("Tenant {value0}ed", { value0: op }),
      );
    } catch (err) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("{value0} failed", { value0: op }),
      );
    } finally {
      setMutating(t.id, false);
    }
  };

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconBuilding className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Tenants")}
          </h1>
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="flex items-center gap-1 rounded border border-border px-2 py-1 text-xs hover:bg-surface-hover disabled:opacity-50"
        >
          <IconRefresh size={12} className={loading ? "animate-spin" : ""} />
          {i18nRich("Refresh")}
        </button>
      </div>
      <Separator />

      <div className="flex-1 overflow-y-auto p-4">
        <div className="mx-auto flex max-w-5xl flex-col gap-4">
          {error && (
            <div className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
              {error}
            </div>
          )}

          <section className="rounded-lg border border-border bg-card p-4">
            <h2 className="mb-3 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              {i18nT("Provision a new tenant")}
            </h2>
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="flex flex-col gap-1 text-xs">
                <span className="text-muted-foreground">{i18nT("Name")}</span>
                <input
                  type="text"
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder={i18nT("Acme Research Lab")}
                  className="rounded border border-border bg-background px-2 py-1.5 text-sm outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50"
                  data-testid="tenant-new-name"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs">
                <span className="text-muted-foreground">
                  {i18nRich("Slug<tag0> {value0} </tag0>", {
                    value0: i18nT("(URL-safe, lowercase)"),
                    tag0: (chunks) => (
                      <span className="ml-1 text-caption text-muted-foreground/70">
                        {chunks}
                      </span>
                    ),
                  })}
                </span>
                <input
                  type="text"
                  value={newSlug}
                  onChange={(e) => setNewSlug(e.target.value)}
                  placeholder={i18nT("acme-research")}
                  className="rounded border border-border bg-background px-2 py-1.5 font-mono text-sm outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50"
                  data-testid="tenant-new-slug"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs">
                <span className="text-muted-foreground">
                  {i18nT("Display name (optional)")}
                </span>
                <input
                  type="text"
                  value={newDisplayName}
                  onChange={(e) => setNewDisplayName(e.target.value)}
                  placeholder={i18nT("Acme Research Lab")}
                  className="rounded border border-border bg-background px-2 py-1.5 text-sm outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs">
                <span className="text-muted-foreground">
                  {i18nT("Description (optional)")}
                </span>
                <input
                  type="text"
                  value={newDescription}
                  onChange={(e) => setNewDescription(e.target.value)}
                  placeholder={i18nT(
                    "Free-form blurb (stored in settings_json)",
                  )}
                  className="rounded border border-border bg-background px-2 py-1.5 text-sm outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50"
                />
              </label>
            </div>
            <div className="mt-3 flex justify-end">
              <button
                onClick={create}
                disabled={creating}
                className="flex items-center gap-1 rounded bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
                data-testid="tenant-create"
              >
                <IconPlus size={12} />
                {i18nT("Create tenant")}
              </button>
            </div>
          </section>

          <section>
            <div className="mb-2 flex items-center justify-between">
              <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                {i18nT("Tenants ( {value0} )", { value0: tenants.length })}
              </h2>
              <label className="flex items-center gap-1.5 text-caption text-muted-foreground">
                <input
                  type="checkbox"
                  checked={includeDeleted}
                  onChange={(e) => setIncludeDeleted(e.target.checked)}
                  data-testid="tenant-include-deleted"
                />
                {i18nT("Show deleted")}
              </label>
            </div>
            <div className="overflow-hidden rounded border border-border">
              {tenants.length === 0 ? (
                <div className="px-3 py-6 text-center text-xs text-muted-foreground">
                  {loading ? i18nT("Loading…") : i18nT("No tenants yet.")}
                </div>
              ) : (
                <table className="w-full text-xs">
                  <thead className="bg-muted/30 text-muted-foreground">
                    <tr>
                      <th className="px-3 py-2 text-left font-medium">
                        {i18nT("Name")}
                      </th>
                      <th className="px-3 py-2 text-left font-medium">
                        {i18nT("Slug")}
                      </th>
                      <th className="px-3 py-2 text-left font-medium">
                        {i18nT("Description")}
                      </th>
                      <th className="px-3 py-2 text-left font-medium">
                        {i18nT("Status")}
                      </th>
                      <th className="px-3 py-2 text-left font-medium">
                        {i18nT("Created")}
                      </th>
                      <th className="px-3 py-2 text-right font-medium"></th>
                    </tr>
                  </thead>
                  <tbody data-testid="tenant-rows">
                    {tenants.map((t) => {
                      const isEditing = editingId === t.id;
                      const isMutating = mutatingIds.has(t.id);
                      const isDeleted = t.status === "deleted";
                      return (
                        <tr
                          key={t.id}
                          className={`border-t border-border ${
                            isDeleted ? "opacity-60" : ""
                          }`}
                          data-testid="tenant-row"
                          data-tenant-slug={t.slug}
                        >
                          <td className="px-3 py-2 font-medium text-foreground">
                            {isEditing ? (
                              <input
                                type="text"
                                value={editName}
                                onChange={(e) => setEditName(e.target.value)}
                                className="w-full rounded border border-border bg-background px-1.5 py-1 text-xs"
                              />
                            ) : (
                              <div className="flex flex-col">
                                <span>{t.name}</span>
                                {t.display_name &&
                                  t.display_name !== t.name && (
                                    <span className="text-caption text-muted-foreground">
                                      {t.display_name}
                                    </span>
                                  )}
                              </div>
                            )}
                          </td>
                          <td className="px-3 py-2 font-mono text-muted-foreground">
                            {t.slug}
                          </td>
                          <td className="px-3 py-2 text-muted-foreground">
                            {isEditing ? (
                              <input
                                type="text"
                                value={editDescription}
                                onChange={(e) =>
                                  setEditDescription(e.target.value)
                                }
                                className="w-full rounded border border-border bg-background px-1.5 py-1 text-xs"
                              />
                            ) : (
                              (t.settings_json?.description ?? "")
                            )}
                          </td>
                          <td className="px-3 py-2">
                            <StatusChip status={t.status} />
                          </td>
                          <td className="px-3 py-2 text-muted-foreground">
                            {formatDateTime(t.created_at)}
                          </td>
                          <td className="px-3 py-2 text-right">
                            {isEditing ? (
                              <div className="flex flex-wrap justify-end gap-2">
                                <button
                                  onClick={cancelEdit}
                                  disabled={savingEdit}
                                  className="min-h-6 rounded border border-border px-2 py-1 text-caption hover:bg-surface-hover disabled:opacity-50"
                                >
                                  {i18nT("Cancel")}
                                </button>
                                <button
                                  onClick={() => saveEdit(t)}
                                  disabled={savingEdit}
                                  className="min-h-6 rounded bg-primary px-2 py-1 text-caption font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
                                >
                                  {i18nT("Save")}
                                </button>
                              </div>
                            ) : (
                              <div className="flex flex-wrap justify-end gap-1">
                                {!isDeleted && (
                                  <button
                                    onClick={() => startEdit(t)}
                                    // Block opening edit on a row with an
                                    // in-flight status flip (would let an
                                    // admin start editing a tenant after
                                    // confirming Delete, then save against
                                    // a tombstoned row), and block opening
                                    // a SECOND row's edit while ANY edit
                                    // is open (single-row edit invariant).
                                    disabled={
                                      isMutating ||
                                      savingEdit ||
                                      editingId !== null
                                    }
                                    className="min-h-6 rounded border border-border px-2 py-1 text-caption hover:bg-surface-hover disabled:opacity-50"
                                    title={i18nT(
                                      "Edit name / display / description",
                                    )}
                                  >
                                    {i18nT("Edit")}
                                  </button>
                                )}
                                {!isDeleted && (
                                  <button
                                    onClick={() => setSettingsTenant(t)}
                                    // Same in-flight + edit guard as Edit:
                                    // settings dialog opens a typed view
                                    // of the row, would be confusing if
                                    // another mutation is mid-flight.
                                    disabled={isMutating}
                                    className="flex min-h-6 items-center gap-1 rounded border border-border px-2 py-1 text-caption hover:bg-surface-hover disabled:opacity-50"
                                    title={i18nT("Quotas + feature flags")}
                                    data-testid="tenant-settings"
                                  >
                                    <IconSettings size={12} />
                                    {i18nRich("Settings")}
                                  </button>
                                )}
                                {!isDeleted && (
                                  <button
                                    onClick={() => setSecretsTenant(t)}
                                    disabled={isMutating}
                                    className="flex min-h-6 items-center gap-1 rounded border border-border px-2 py-1 text-caption hover:bg-surface-hover disabled:opacity-50"
                                    title={i18nT("Encrypted credentials")}
                                    data-testid="tenant-secrets"
                                  >
                                    <IconKey size={12} />
                                    {i18nRich("Secrets")}
                                  </button>
                                )}
                                {!isDeleted && (
                                  <Link
                                    to={`/admin/tenant-sso?tenant_id=${encodeURIComponent(t.id)}`}
                                    className="flex min-h-6 items-center gap-1 rounded border border-border px-2 py-1 text-caption hover:bg-surface-hover"
                                    title={i18nT("Tenant SSO")}
                                    aria-label={i18nT(
                                      "Manage SSO for {value0}",
                                      { value0: t.name },
                                    )}
                                  >
                                    <IconFingerprint size={12} />
                                    {i18nRich("SSO")}
                                  </Link>
                                )}
                                {!isDeleted && (
                                  <Link
                                    to={`/admin/branding?tenant_id=${encodeURIComponent(t.id)}`}
                                    className="flex min-h-6 items-center gap-1 rounded border border-border px-2 py-1 text-caption hover:bg-surface-hover"
                                    title={i18nT("Brand and appearance")}
                                    aria-label={i18nT(
                                      "Edit branding for {value0}",
                                      { value0: t.name },
                                    )}
                                  >
                                    <IconBrush size={12} />
                                    {i18nRich("Branding")}
                                  </Link>
                                )}
                                {!isDeleted && (
                                  <Link
                                    to={`/admin/custom-domains?tenant_id=${encodeURIComponent(t.id)}`}
                                    className="flex min-h-6 items-center gap-1 rounded border border-border px-2 py-1 text-caption hover:bg-surface-hover"
                                    title={i18nT("Custom domains")}
                                    aria-label={i18nT(
                                      "Manage domains for {value0}",
                                      { value0: t.name },
                                    )}
                                  >
                                    <IconGlobe size={12} />
                                    {i18nRich("Domains")}
                                  </Link>
                                )}
                                {t.status === "active" && (
                                  <button
                                    onClick={() => flipStatus(t, "suspend")}
                                    disabled={isMutating}
                                    className="flex min-h-6 items-center gap-1 rounded border border-amber-500/40 px-2 py-1 text-caption text-amber-600 hover:bg-amber-500/10 disabled:opacity-50 dark:text-amber-400"
                                    title={i18nT("Suspend")}
                                    data-testid="tenant-suspend"
                                  >
                                    <IconPlayerPause size={12} />
                                    {i18nRich("Suspend")}
                                  </button>
                                )}
                                {t.status === "suspended" && (
                                  <button
                                    onClick={() => flipStatus(t, "restore")}
                                    disabled={isMutating}
                                    className="flex min-h-6 items-center gap-1 rounded border border-emerald-500/40 px-2 py-1 text-caption text-emerald-600 hover:bg-emerald-500/10 disabled:opacity-50 dark:text-emerald-400"
                                    title={i18nT("Restore")}
                                    data-testid="tenant-restore"
                                  >
                                    <IconPlayerPlay size={12} />
                                    {i18nRich("Restore")}
                                  </button>
                                )}
                                <Button
                                  variant="ghost"
                                  size="icon-xs"
                                  onClick={() => {
                                    window.location.href = `/api/admin/tenants/${t.id}/export-archive`;
                                  }}
                                  disabled={isMutating}
                                  title={i18nT("Download data archive (ZIP)")}
                                  data-testid="tenant-export-archive"
                                  aria-label={i18nT("Download data archive")}
                                >
                                  <IconDownload size={14} />
                                </Button>
                                {!isDeleted && (
                                  <Button
                                    variant="ghost"
                                    size="icon-xs"
                                    onClick={() => flipStatus(t, "delete")}
                                    disabled={isMutating}
                                    title={i18nT("Delete (soft)")}
                                    data-testid="tenant-delete"
                                    aria-label={i18nT("Delete tenant")}
                                    className="hover:text-destructive"
                                  >
                                    <IconTrash size={14} />
                                  </Button>
                                )}
                              </div>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </div>
          </section>
        </div>
      </div>
      {settingsTenant && (
        <AdminTenantSettingsDialog
          tenantId={settingsTenant.id}
          tenantName={settingsTenant.name}
          open={true}
          onClose={() => setSettingsTenant(null)}
          onSaved={() => load()}
        />
      )}
      {secretsTenant && (
        <AdminTenantSecretsDialog
          tenantId={secretsTenant.id}
          tenantName={secretsTenant.name}
          open={true}
          onClose={() => setSecretsTenant(null)}
        />
      )}
    </div>
  );
}
