/**
 * Admin embed token management.
 *
 * Operators issue read-only embed tokens for published datasets
 * and paste the resulting URL/snippet into their external site.
 * The plaintext token is shown exactly once; subsequent visits
 * show only the token ID + metadata.
 *
 * Route: /admin/embeds
 */

import { IconCode, IconCopy, IconLoader2, IconPlus } from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import {
  AssetPickerInput,
  type AssetPickerValue,
} from "@/components/shared/AssetPickerInput";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import type { AssetKind } from "@/modules/workspace/api";
import { useAuth } from "@/providers/AuthProvider";
import { useConfirm } from "@/providers/ConfirmProvider";
import { useActiveProject } from "@/hooks/useActiveProject";
import { AdminPageHeader } from "./adminUxControls";
import { AdminEmbedTokenRow, type AdminEmbedToken } from "./AdminEmbedTokenRow";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface IssueResponse {
  id: string;
  plaintext: string;
  asset_kind: string;
  asset_id: string;
  content_mode: "snapshot" | "interactive_network";
  expires_at: string | null;
  max_views: number | null;
  created_at: string;
  promotion_label: string | null;
  promotion_url: string | null;
}

const EMBED_KIND: AssetKind = "published_dataset";

function EmbedUrl({ plaintext }: { plaintext: string }) {
  const { t: i18nT } = useI18n();
  const url = `${window.location.origin}/embed/${plaintext}`;
  const snippet = `<iframe src="${url}" width="100%" height="400" frameborder="0" allowfullscreen></iframe>`;
  return (
    <div className="space-y-3">
      <div>
        <div className="mb-1 text-xs font-medium text-muted-foreground">
          {i18nT("Embed URL")}
        </div>
        <div className="flex items-center gap-2">
          <code className="flex-1 rounded border border-border bg-muted px-2 py-1.5 text-xs break-all">
            {url}
          </code>
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              void navigator.clipboard.writeText(url);
              toast.success(i18nT("URL copied"));
            }}
          >
            <IconCopy className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>
      <div>
        <div className="mb-1 text-xs font-medium text-muted-foreground">
          {i18nT("iframe snippet")}
        </div>
        <div className="flex items-start gap-2">
          <code className="flex-1 rounded border border-border bg-muted px-2 py-1.5 text-xs break-all whitespace-pre-wrap">
            {snippet}
          </code>
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              void navigator.clipboard.writeText(snippet);
              toast.success(i18nT("Snippet copied"));
            }}
          >
            <IconCopy className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>
      <p className="text-xs text-amber-600 dark:text-amber-400">
        {i18nT(
          "Save this now. The token cannot be recovered from the server after you close this dialog.",
        )}
      </p>
    </div>
  );
}

export function AdminEmbeds() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [tokens, setTokens] = useState<AdminEmbedToken[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [includeRevoked, setIncludeRevoked] = useState(false);
  const [includeExpired, setIncludeExpired] = useState(false);

  // Issue form
  const [asset, setAsset] = useState<AssetPickerValue | null>(null);
  const [expiresAt, setExpiresAt] = useState("");
  const [maxViews, setMaxViews] = useState("");
  const [interactiveNetwork, setInteractiveNetwork] = useState(false);
  const [promotionLabel, setPromotionLabel] = useState("");
  const [promotionUrl, setPromotionUrl] = useState("");
  const [issuing, setIssuing] = useState(false);

  // One-time reveal after issue
  const [issued, setIssued] = useState<IssueResponse | null>(null);

  const confirm = useConfirm();
  const { user } = useAuth();
  const { activeProject } = useActiveProject();
  // Tenant-scoped embed tokens should follow the project context for
  // system admins. Tenant admins keep their JWT tenant as the fallback.
  const tenantId = useMemo(
    () => activeProject?.tenant_id ?? user?.tenant_id ?? "",
    [activeProject?.tenant_id, user?.tenant_id],
  );
  const canManageTenantEmbeds = Boolean(tenantId);

  const load = useCallback(async () => {
    // Defer until the auth token has decoded and a tenant context
    // exists. System admins derive it from the active project.
    if (!user || !canManageTenantEmbeds) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({
        asset_kind: EMBED_KIND,
        include_revoked: String(includeRevoked),
        include_expired: String(includeExpired),
      });
      const headers: Record<string, string> = {};
      if (tenantId) headers["X-Tenant-Id"] = tenantId;
      const data = await apiFetch<AdminEmbedToken[]>(
        `/embeds?${params.toString()}`,
        {
          headers,
        },
      );
      setTokens(data ?? []);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : defineSourceText("Failed to load tokens"));
    } finally {
      setLoading(false);
    }
  }, [canManageTenantEmbeds, includeRevoked, includeExpired, tenantId, user]);

  useEffect(() => {
    void load();
  }, [load]);

  async function handleIssue() {
    if (!asset) {
      toast.error(i18nT("Publication is required"));
      return;
    }
    if (!canManageTenantEmbeds) {
      toast.error(
        i18nT("Select a tenant-scoped project before issuing an embed token"),
      );
      return;
    }
    setIssuing(true);
    try {
      const body: Record<string, unknown> = {
        asset_kind: EMBED_KIND,
        asset_id: asset.id,
        content_mode: interactiveNetwork ? "interactive_network" : "snapshot",
      };
      if (expiresAt.trim()) {
        const d = new Date(expiresAt.trim());
        if (isNaN(d.getTime())) {
          toast.error(i18nT("Invalid expiry date"));
          setIssuing(false);
          return;
        }
        body.expires_at = d.toISOString();
      }
      const views = parseInt(maxViews.trim(), 10);
      if (maxViews.trim() && (!Number.isInteger(views) || views < 1)) {
        toast.error(i18nT("Max views must be a positive integer"));
        setIssuing(false);
        return;
      }
      if (maxViews.trim() && !interactiveNetwork) body.max_views = views;
      if (promotionLabel.trim() || promotionUrl.trim()) {
        if (!promotionLabel.trim() || !promotionUrl.trim()) {
          toast.error(i18nT("Link label and HTTPS URL are both required"));
          setIssuing(false);
          return;
        }
        body.promotion_label = promotionLabel.trim();
        body.promotion_url = promotionUrl.trim();
      }

      const headers: Record<string, string> = {};
      if (tenantId) headers["X-Tenant-Id"] = tenantId;

      const result = await apiFetch<IssueResponse>("/embeds", {
        method: "POST",
        headers,
        body: JSON.stringify(body),
      });
      setIssued(result);
      setAsset(null);
      setExpiresAt("");
      setMaxViews("");
      setInteractiveNetwork(false);
      setPromotionLabel("");
      setPromotionUrl("");
      // Optimistic prepend — avoids a second round-trip. The issued
      // response has all fields the list row needs; view_count starts
      // at 0 and revoked_at is null by definition.
      setTokens((prev) => [
        {
          id: result.id,
          asset_kind: result.asset_kind,
          asset_id: result.asset_id,
          content_mode: result.content_mode,
          expires_at: result.expires_at,
          max_views: result.max_views,
          view_count: 0,
          revoked_at: null,
          created_at: result.created_at,
          created_by: null,
        },
        ...prev,
      ]);
    } catch (e: unknown) {
      toast.error(
        e instanceof Error ? e.message : i18nT("Failed to issue token"),
      );
    } finally {
      setIssuing(false);
    }
  }

  async function handleRevoke(tokenId: string) {
    const ok = await confirm({
      title: i18nT("Revoke embed token?"),
      description: i18nT(
        "All existing iframes using this token will stop working immediately.",
      ),
      confirmLabel: i18nT("Revoke"),
    });
    if (!ok) return;
    if (!canManageTenantEmbeds) {
      toast.error(
        i18nT("Select a tenant-scoped project before revoking embed tokens"),
      );
      return;
    }
    try {
      const headers: Record<string, string> = {};
      if (tenantId) headers["X-Tenant-Id"] = tenantId;
      await apiFetch(`/embeds/${tokenId}`, { method: "DELETE", headers });
      toast.success(i18nT("Token revoked"));
      await load();
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Failed to revoke"));
    }
  }

  return (
    <div className="space-y-4 p-3">
      <AdminPageHeader
        icon={<IconCode />}
        title={i18nT("Embed Tokens")}
        description={
          defineSourceText("Issue read-only embed tokens for published datasets. Each token generates an iframe-embeddable public URL with no login required.")
        }
      />

      {/* Issue form */}
      <div className="space-y-4 rounded border border-border p-4">
        <div className="text-sm font-semibold">{i18nT("Issue new token")}</div>
        {!canManageTenantEmbeds && (
          <div className="rounded border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
            {i18nT(
              "Select a tenant-scoped project before managing embed tokens.",
            )}
          </div>
        )}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div className="space-y-1 sm:col-span-3">
            <div className="text-xs font-medium text-muted-foreground">
              {i18nT("Publication")}
            </div>
            <AssetPickerInput
              value={asset}
              onChange={setAsset}
              kindFilter={EMBED_KIND}
              projectIdFilter={activeProject?.id}
              placeholder={i18nT("Search published datasets by name")}
              disabled={!canManageTenantEmbeds}
              testId="embed-publication-picker"
            />
          </div>
          <div className="space-y-1">
            <div className="text-xs font-medium text-muted-foreground">
              {i18nT("Expires at (optional)")}
            </div>
            <Input
              type="datetime-local"
              value={expiresAt}
              onChange={(e) => setExpiresAt(e.target.value)}
            />
          </div>
          <div className="space-y-1">
            <div className="text-xs font-medium text-muted-foreground">
              {i18nT("Max views (optional)")}
            </div>
            <Input
              type="number"
              min="1"
              placeholder={i18nT("unlimited")}
              value={maxViews}
              onChange={(e) => setMaxViews(e.target.value)}
              disabled={interactiveNetwork}
            />
          </div>
          <label className="flex items-center gap-2 self-end pb-2 text-xs">
            <input
              type="checkbox"
              checked={interactiveNetwork}
              onChange={(event) => {
                setInteractiveNetwork(event.target.checked);
                if (event.target.checked) setMaxViews("");
              }}
              className="h-3.5 w-3.5"
            />
            {i18nT("Interactive full-graph explorer")}
          </label>
          {interactiveNetwork && (
            <>
              <div className="space-y-1">
                <div className="text-xs font-medium text-muted-foreground">
                  {i18nT("Link label (optional)")}
                </div>
                <Input
                  value={promotionLabel}
                  maxLength={80}
                  placeholder={i18nT("Dataset")}
                  onChange={(event) => setPromotionLabel(event.target.value)}
                />
              </div>
              <div className="space-y-1 sm:col-span-2">
                <div className="text-xs font-medium text-muted-foreground">
                  {i18nT("HTTPS link")}
                </div>
                <Input
                  type="url"
                  value={promotionUrl}
                  placeholder="https://github.com/…"
                  onChange={(event) => setPromotionUrl(event.target.value)}
                />
              </div>
            </>
          )}
          <div className="flex items-end">
            <Button
              onClick={handleIssue}
              disabled={issuing || !asset || !canManageTenantEmbeds}
              className="w-full"
            >
              {issuing ? (
                <IconLoader2 className="mr-1.5 h-4 w-4 animate-spin" />
              ) : (
                <IconPlus className="mr-1.5 h-4 w-4" />
              )}{" "}
              {i18nRich("Issue token")}
            </Button>
          </div>
        </div>
      </div>

      {/* One-time reveal */}
      {issued && (
        <div className="rounded-lg border border-green-500/30 bg-green-500/10 p-4 space-y-3">
          <div className="text-sm font-semibold text-green-700 dark:text-green-400">
            {i18nT("Token issued — copy the URL now")}
          </div>
          <EmbedUrl plaintext={issued.plaintext} />
          <Button
            size="sm"
            variant="outline"
            onClick={() => setIssued(null)}
            className="mt-2"
          >
            {i18nT("Dismiss")}
          </Button>
        </div>
      )}

      <Separator />

      {/* Token list */}
      <div className="flex items-center justify-between">
        <div className="text-sm font-semibold">{i18nT("Issued tokens")}</div>
        <div className="flex items-center gap-4 text-sm">
          <label className="flex items-center gap-1.5 cursor-pointer">
            <input
              type="checkbox"
              checked={includeRevoked}
              onChange={(e) => setIncludeRevoked(e.target.checked)}
              className="h-3.5 w-3.5"
            />
            {i18nT("Show revoked")}
          </label>
          <label className="flex items-center gap-1.5 cursor-pointer">
            <input
              type="checkbox"
              checked={includeExpired}
              onChange={(e) => setIncludeExpired(e.target.checked)}
              className="h-3.5 w-3.5"
            />
            {i18nT("Show expired")}
          </label>
        </div>
      </div>

      {error && (
        <div className="rounded-lg bg-destructive/10 px-4 py-3 text-sm text-destructive">
          {error}
        </div>
      )}

      {!canManageTenantEmbeds ? (
        <div className="py-8 text-center text-sm text-muted-foreground">
          {i18nT(
            "Embed tokens are tenant scoped. Choose a tenant-scoped project from the project switcher to list and issue tokens.",
          )}
        </div>
      ) : loading ? (
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <IconLoader2 className="h-4 w-4 animate-spin" />
          {i18nRich("Loading tokens...")}
        </div>
      ) : tokens.length === 0 ? (
        <div className="py-8 text-center text-sm text-muted-foreground">
          {i18nT("No active embed tokens. Issue one above to get started.")}
        </div>
      ) : (
        <div className="space-y-2">
          {tokens.map((t) => (
            <AdminEmbedTokenRow
              key={t.id}
              token={t}
              tenantId={tenantId}
              onRevoke={(tokenId) => void handleRevoke(tokenId)}
            />
          ))}
        </div>
      )}
    </div>
  );
}
