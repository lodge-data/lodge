import { IconPlus, IconTrash } from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { ApiRequestError, apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { nativeSelectCls } from "@/modules/custom-fields/styles";
import {
  deleteAssetPermission,
  listAssetPermissions,
  upsertAssetPermission,
  type AssetPermission,
  type AssetPermissionList,
  type AssetPermissionRole,
} from "@/modules/members/assetShareApi";
import type { AssetKind } from "@/modules/workspace/api";
import { useConfirm } from "@/providers/ConfirmProvider";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";

const DEFAULT_ROLES: AssetPermissionRole[] = ["viewer", "editor", "admin"];

interface AssetShareDialogProps {
  open: boolean;
  onClose: () => void;
  kind: AssetKind;
  assetId: string;
}

interface UserLookupRow {
  id: string;
  email: string;
  display_name: string | null;
}

interface AdminUsersResponse {
  users: UserLookupRow[];
}

function errMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiRequestError) return e.message || fallback;
  return fallback;
}

export function AssetShareDialog({
  open,
  onClose,
  kind,
  assetId,
}: AssetShareDialogProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [data, setData] = useState<AssetPermissionList | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [newUserId, setNewUserId] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const [searchMatches, setSearchMatches] = useState<UserLookupRow[]>([]);
  // Once a /admin/users search returns 403/404, stop trying — the
  // caller is project-admin-only and the UUID field is the contract.
  const [searchAvailable, setSearchAvailable] = useState(true);
  const [newRole, setNewRole] = useState<AssetPermissionRole>("viewer");
  const [busy, setBusy] = useState(false);
  const confirm = useConfirm();

  const refresh = useCallback(async () => {
    try {
      setErr(null);
      const res = await listAssetPermissions(kind, assetId);
      setData(res);
    } catch (e) {
      setErr(errMessage(e, "Unable to load permissions"));
    }
  }, [kind, assetId]);

  useEffect(() => {
    if (open) {
      setNewUserId("");
      setSearchInput("");
      setSearchMatches([]);
      setNewRole("viewer");
      refresh();
    }
  }, [open, refresh]);

  // Email autocomplete via /admin/users?search=. Best-effort — system
  // admins get the dropdown; project-admin-only callers see a 403 once
  // and we silently fall back to the raw-UUID input. Debounced so
  // each keystroke doesn't fire its own request — typing "alice@..."
  // sends one search instead of nine.
  useEffect(() => {
    const trimmed = searchInput.trim();
    if (!searchAvailable || !trimmed || trimmed === newUserId) {
      setSearchMatches([]);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void (async () => {
        try {
          const res = await apiFetch<AdminUsersResponse>(
            `/admin/users?search=${encodeURIComponent(trimmed)}&limit=5`,
          );
          if (!cancelled) {
            setSearchMatches(res.users);
          }
        } catch (e) {
          if (cancelled) return;
          // Project-admin-without-system-admin returns 403/404 here.
          // Disable the lookup so we don't spam the endpoint per
          // keystroke; the UUID input still works.
          if (
            e instanceof ApiRequestError &&
            (e.status === 403 || e.status === 404)
          ) {
            setSearchAvailable(false);
          }
          setSearchMatches([]);
        }
      })();
    }, 250);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [searchInput, newUserId, searchAvailable]);

  const roles = data?.roles ?? DEFAULT_ROLES;

  const onAdd = useCallback(async () => {
    const trimmed = newUserId.trim();
    if (!trimmed) return;
    setBusy(true);
    try {
      await upsertAssetPermission(kind, assetId, trimmed, newRole);
      toast.success(i18nT("Shared"));
      setNewUserId("");
      refresh();
    } catch (e) {
      toast.error(errMessage(e, "Failed to share"));
    } finally {
      setBusy(false);
    }
  }, [newUserId, kind, assetId, newRole, i18nT, refresh]);

  const onRoleChange = useCallback(
    async (p: AssetPermission, nextRole: AssetPermissionRole) => {
      if (p.role === nextRole) return;
      try {
        await upsertAssetPermission(kind, assetId, p.user_id, nextRole);
        refresh();
      } catch (e) {
        toast.error(errMessage(e, "Failed to update role"));
      }
    },
    [kind, assetId, refresh],
  );

  const onRemove = useCallback(
    async (p: AssetPermission) => {
      const label = p.email ?? p.user_id;
      const ok = await confirm({
        title: i18nT("Remove access?"),
        description: defineText(
          "{value0} will lose their asset-level override.",
          { value0: label },
        ),
        confirmLabel: i18nT("Remove"),
        variant: "destructive",
      });
      if (!ok) return;
      try {
        await deleteAssetPermission(kind, assetId, p.user_id);
        refresh();
      } catch (e) {
        toast.error(errMessage(e, "Failed to remove"));
      }
    },
    [confirm, i18nT, kind, assetId, refresh],
  );

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>{i18nT("Share this asset")}</DialogTitle>
          <DialogDescription className="text-xs">
            {i18nT(
              "Grant a specific user an elevated role on this asset. Overrides can only elevate above the project-level role — a project admin stays admin regardless.",
            )}
          </DialogDescription>
        </DialogHeader>
        {err && (
          <div className="rounded-md border border-destructive/40 bg-destructive/10 p-2 text-sm text-destructive">
            {err}
          </div>
        )}
        <div className="space-y-2">
          {searchAvailable && (
            <div className="relative">
              <label
                className="mb-1 block text-xs font-medium"
                htmlFor="share-user-search"
              >
                {i18nT("Find user by email")}
              </label>
              <Input
                id="share-user-search"
                value={searchInput}
                onChange={(e) => {
                  setSearchInput(e.target.value);
                  setNewUserId("");
                }}
                placeholder={i18nT("someone@team.local")}
              />
              {searchMatches.length > 0 && (
                <ul className="absolute z-10 mt-1 max-h-40 w-full overflow-auto rounded border border-border bg-card text-sm shadow">
                  {searchMatches.map((u) => (
                    <li key={u.id}>
                      <button
                        type="button"
                        onClick={() => {
                          setNewUserId(u.id);
                          setSearchInput(u.email);
                          setSearchMatches([]);
                        }}
                        className="block w-full px-2 py-1.5 text-left hover:bg-surface-hover"
                      >
                        <span className="font-medium">
                          {u.display_name ?? u.email}
                        </span>
                        {u.display_name && (
                          <span className="ml-2 text-xs text-muted-foreground">
                            {u.email}
                          </span>
                        )}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          <div className="flex items-end gap-2">
            <div className="flex-1">
              <label
                className="mb-1 block text-xs font-medium"
                htmlFor="share-user-id"
              >
                {i18nT("User ID {value0}", { value0: " " })}{" "}
                {!searchAvailable && (
                  <span className="ml-2 text-xs font-normal text-muted-foreground">
                    {i18nT("(paste UUID — search needs system-admin)")}
                  </span>
                )}
              </label>
              <Input
                id="share-user-id"
                value={newUserId}
                onChange={(e) => setNewUserId(e.target.value)}
                placeholder={i18nT("uuid")}
              />
            </div>
            <div>
              <label
                className="mb-1 block text-xs font-medium"
                htmlFor="share-role"
              >
                {i18nT("Role")}
              </label>
              <select
                id="share-role"
                className={nativeSelectCls}
                value={newRole}
                onChange={(e) =>
                  setNewRole(e.target.value as AssetPermissionRole)
                }
              >
                {roles.map((r) => (
                  <option key={r} value={r}>
                    {r}
                  </option>
                ))}
              </select>
            </div>
            <Button onClick={onAdd} disabled={busy || !newUserId.trim()}>
              <IconPlus size={14} className="mr-1" /> {i18nRich("Share")}
            </Button>
          </div>
        </div>
        <Separator />
        <div className="max-h-64 overflow-y-auto">
          {data === null && (
            <div className="text-sm text-muted-foreground">
              {i18nT("Loading…")}
            </div>
          )}
          {data && data.permissions.length === 0 && (
            <div className="text-sm text-muted-foreground">
              {i18nT("No asset-level overrides yet.")}
            </div>
          )}
          {data && data.permissions.length > 0 && (
            <table className="w-full text-sm">
              <tbody>
                {data.permissions.map((p) => (
                  <tr key={p.user_id} className="border-b border-border">
                    <td className="py-2 pr-2">
                      <div className="font-medium">
                        {p.display_name ?? p.email ?? p.user_id}
                      </div>
                      {p.email && p.display_name && (
                        <div className="text-xs text-muted-foreground">
                          {p.email}
                        </div>
                      )}
                    </td>
                    <td className="py-2 pr-2">
                      <select
                        className={nativeSelectCls}
                        value={p.role}
                        onChange={(e) =>
                          onRoleChange(p, e.target.value as AssetPermissionRole)
                        }
                      >
                        {roles.map((r) => (
                          <option key={r} value={r}>
                            {r}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="py-2 text-right">
                      <Button
                        size="icon"
                        variant="ghost"
                        onClick={() => onRemove(p)}
                        aria-label={i18nT("Remove {value0}", {
                          value0: p.email ?? p.user_id,
                        })}
                      >
                        <IconTrash size={14} />
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            {i18nT("Close")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
