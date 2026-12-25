import { IconKey, IconTrash } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { formatDateTime } from "@/lib/format";
import { useConfirm } from "@/providers/ConfirmProvider";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

/** Per-tenant encrypted secrets dialog (PR 15.5).
 *
 * The contract from the backend: PUT sets/rotates, GET lists keys with
 * metadata only (no plaintext or ciphertext), DELETE is idempotent
 * (always 204). Plaintext is NEVER returned over the wire — even on
 * create — so the UI only needs to render keys + last-rotated and a
 * write-only input for new values.
 *
 * Mirrors the backend regex `^[a-z](?:[a-z0-9_]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9_]*[a-z0-9])?)*$`
 * client-side so a typo fails before a 422 round-trip. Length cap 128
 * matches the service-layer cap. */

const KEY_RE =
  /^[a-z](?:[a-z0-9_]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9_]*[a-z0-9])?)*$/;
const MAX_KEY_LENGTH = 128;
const MAX_VALUE_LENGTH = 4096;

interface SecretRow {
  id: string;
  tenant_id: string;
  key: string;
  created_by_user_id: string | null;
  created_at: string;
  last_rotated_at: string;
}

interface AdminTenantSecretsDialogProps {
  tenantId: string;
  tenantName: string;
  open: boolean;
  onClose: () => void;
}

export function AdminTenantSecretsDialog({
  tenantId,
  tenantName,
  open,
  onClose,
}: AdminTenantSecretsDialogProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [rows, setRows] = useState<SecretRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [newKey, setNewKey] = useState("");
  const [newValue, setNewValue] = useState("");
  const [saving, setSaving] = useState(false);
  // Per-row pending state for the trash button so a double-click can't
  // fire two concurrent DELETEs. Idempotent at the backend, but
  // distinct UI feedback matters.
  const [mutatingKeys, setMutatingKeys] = useState<Set<string>>(new Set());

  const setMutating = (key: string, on: boolean) =>
    setMutatingKeys((prev) => {
      const next = new Set(prev);
      if (on) next.add(key);
      else next.delete(key);
      return next;
    });

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await apiFetch<SecretRow[]>(
        `/admin/tenants/${encodeURIComponent(tenantId)}/secrets`,
      );
      setRows(list);
    } catch (e) {
      setError(e instanceof Error ? e.message : defineSourceText("Failed to load"));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!open) return;
    load();
    // load is fresh per render and depends on tenantId; ESLint's
    // exhaustive-deps would force a useCallback here. Keeping inline
    // since it's only called from this useEffect + the post-write
    // refresh below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, tenantId]);

  const setSecret = async () => {
    const key = newKey.trim().toLowerCase();
    if (key.length > MAX_KEY_LENGTH || !KEY_RE.test(key)) {
      toast.error(
        i18nT(
          "Key must be lowercase, dot-separated, alphanumeric on both ends, max 128 chars",
        ),
      );
      return;
    }
    if (!newValue) {
      toast.error(i18nT("Value is required"));
      return;
    }
    if (newValue.length > MAX_VALUE_LENGTH) {
      toast.error(
        i18nT("Value too long (max {value0} chars)", {
          value0: MAX_VALUE_LENGTH,
        }),
      );
      return;
    }
    setSaving(true);
    try {
      await apiFetch<SecretRow>(
        `/admin/tenants/${encodeURIComponent(tenantId)}/secrets/${encodeURIComponent(key)}`,
        {
          method: "PUT",
          body: JSON.stringify({ value: newValue }),
        },
      );
      // Clear the value field IMMEDIATELY so it doesn't sit in the DOM
      // longer than necessary. The key field stays so an admin who
      // mistyped can correct without re-entering the name.
      setNewValue("");
      // If this was a rotation (existing key), keep the row visible —
      // the user just rotated. If it was new, refresh to show it.
      const wasRotation = rows.some((r) => r.key === key);
      if (!wasRotation) setNewKey("");
      toast.success(
        wasRotation ? i18nT("Secret rotated") : i18nT("Secret added"),
      );
      load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : i18nT("Save failed"));
    } finally {
      setSaving(false);
    }
  };

  const remove = async (row: SecretRow) => {
    if (
      !(await confirm({
        title: defineText('Delete secret "{value0}"?', { value0: row.key }),
        description: i18nT(
          "Removes the encrypted value from this tenant. Cannot be undone — to recover you'll need to set a fresh value.",
        ),
        confirmLabel: i18nT("Delete"),
        variant: "destructive",
      }))
    )
      return;
    setMutating(row.key, true);
    try {
      await apiFetch(
        `/admin/tenants/${encodeURIComponent(tenantId)}/secrets/${encodeURIComponent(row.key)}`,
        { method: "DELETE" },
      );
      toast.success(i18nT("Secret deleted"));
      load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : i18nT("Delete failed"));
    } finally {
      setMutating(row.key, false);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <DialogContent className="max-w-2xl" data-testid="tenant-secrets-dialog">
        <DialogHeader>
          <DialogTitle>
            {i18nT("Secrets — {value0}", { value0: tenantName })}
          </DialogTitle>
          <DialogDescription>
            {i18nT(
              "Encrypted-at-rest credentials for this tenant. Values are never displayed back — to rotate, set a new value. To recover from a leak, rotate.",
            )}
          </DialogDescription>
        </DialogHeader>

        {loading && rows.length === 0 ? (
          <div className="py-6 text-center text-xs text-muted-foreground">
            {i18nT("Loading…")}
          </div>
        ) : (
          <div className="flex flex-col gap-4 text-sm">
            {error && (
              <div className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
                {error}
              </div>
            )}

            <section className="rounded-lg border border-border bg-card p-3">
              <h3 className="mb-2 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                <IconKey size={12} />
                {i18nRich("Set or rotate a secret")}
              </h3>
              <div className="grid gap-2 sm:grid-cols-[1fr_2fr_auto]">
                <input
                  type="text"
                  value={newKey}
                  onChange={(e) => setNewKey(e.target.value)}
                  placeholder={i18nT("oidc.client_secret")}
                  className="rounded border border-border bg-background px-2 py-1 font-mono text-xs outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50"
                  data-testid="secret-new-key"
                />
                <input
                  type="password"
                  // ``autoComplete="new-password"`` keeps password
                  // managers from auto-filling unrelated saved values
                  // and from offering to save THIS value (which is a
                  // tenant secret, not a user credential — saving it
                  // in the admin's keyring is the wrong place).
                  autoComplete="new-password"
                  value={newValue}
                  onChange={(e) => setNewValue(e.target.value)}
                  placeholder={i18nT("value (write-only)")}
                  className="rounded border border-border bg-background px-2 py-1 text-xs outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50"
                  data-testid="secret-new-value"
                />
                <button
                  onClick={setSecret}
                  disabled={saving || !newKey.trim() || !newValue}
                  className="rounded bg-primary px-3 py-1 text-xs font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
                  data-testid="secret-save"
                >
                  {saving ? i18nT("Saving…") : i18nT("Save")}
                </button>
              </div>
            </section>

            <section>
              <h3 className="mb-2 text-xs font-semibold text-muted-foreground">
                {i18nRich("Stored secrets ( {value0} )", {
                  value0: rows.length,
                })}
              </h3>
              <div className="overflow-hidden rounded border border-border">
                {rows.length === 0 ? (
                  <div className="px-3 py-6 text-center text-xs text-muted-foreground">
                    {i18nT("No secrets stored for this tenant yet.")}
                  </div>
                ) : (
                  <table className="w-full text-xs" data-testid="secrets-table">
                    <thead className="bg-muted/30 text-muted-foreground">
                      <tr>
                        <th className="px-3 py-1.5 text-left font-medium">
                          {i18nT("Key")}
                        </th>
                        <th className="px-3 py-1.5 text-left font-medium">
                          {i18nT("Last rotated")}
                        </th>
                        <th className="px-3 py-1.5 text-right"></th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((r) => {
                        const isMutating = mutatingKeys.has(r.key);
                        return (
                          <tr
                            key={r.id}
                            className="border-t border-border"
                            data-secret-key={r.key}
                          >
                            <td className="px-3 py-1.5 font-mono">{r.key}</td>
                            <td className="px-3 py-1.5 text-muted-foreground">
                              {formatDateTime(r.last_rotated_at)}
                            </td>
                            <td className="px-3 py-1.5 text-right">
                              <button
                                onClick={() => remove(r)}
                                disabled={isMutating}
                                className="text-muted-foreground hover:text-destructive disabled:opacity-50"
                                title={i18nT("Delete")}
                                data-testid="secret-delete"
                              >
                                <IconTrash size={14} />
                              </button>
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
        )}

        <DialogFooter>
          <button
            onClick={onClose}
            className="rounded border border-border px-3 py-1.5 text-xs hover:bg-surface-hover"
          >
            {i18nT("Close")}
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
