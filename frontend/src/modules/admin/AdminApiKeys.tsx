import {
  IconAlertCircle,
  IconCheck,
  IconCopy,
  IconKey,
  IconPlus,
  IconRefresh,
  IconTrash,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { MERGE_SCOPE } from "./apiKeyScopePresets";
import { apiFetch, ApiRequestError } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Separator } from "@/components/ui/separator";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  defineSourceText,
  useI18n,
  defineText,
  getActiveLocale,
} from "@/lib/i18n";
import {
  ApiKeyIssueDialog,
  type ApiKeyDraft,
} from "@/modules/admin/ApiKeyIssueDialog";

interface ApiKeyRow {
  id: string;
  name: string;
  user_id: string;
  key_prefix: string;
  created_by: string;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  scopes: string[];
  project_ids: string[] | null;
  expires_at: string | null;
}

interface IssuedApiKey extends ApiKeyRow {
  plaintext: string;
}

/** Admin page for issuing + revoking personal API keys.
 *
 * Issuance reveals the plaintext exactly once in a copy-to-
 * clipboard panel — clients MUST capture it on that screen;
 * the server cannot display it again. Revoke is not idempotent:
 * the backend returns 404 on a second revoke so the endpoint
 * can't double as a key-existence oracle. The UI mirrors that
 * by disabling the revoke button + showing the revoked
 * timestamp once a row is revoked. */
export function AdminApiKeys() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [rows, setRows] = useState<ApiKeyRow[]>([]);
  const [includeRevoked, setIncludeRevoked] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [issueOpen, setIssueOpen] = useState(false);
  const [issuing, setIssuing] = useState(false);
  const [issued, setIssued] = useState<IssuedApiKey | null>(null);
  const [copied, setCopied] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<ApiKeyRow[]>(
        `/api-keys${includeRevoked ? "?include_revoked=true" : ""}`,
      );
      setRows(data);
    } catch (err) {
      setError(
        err instanceof ApiRequestError
          ? err.message
          : err instanceof Error
            ? err.message
            : defineSourceText("Failed to load"),
      );
    } finally {
      setLoading(false);
    }
  }, [includeRevoked]);

  useEffect(() => {
    load();
  }, [load]);

  const handleIssue = useCallback(
    async (draft: ApiKeyDraft) => {
      if (issuing) return;
      setIssuing(true);
      try {
        const result = await apiFetch<IssuedApiKey>("/api-keys", {
          method: "POST",
          body: JSON.stringify(draft),
        });
        setIssued(result);
        setIssueOpen(false);
        setCopied(false);
        load();
      } catch (err) {
        const msg =
          err instanceof ApiRequestError
            ? err.message
            : err instanceof Error
              ? err.message
              : "Issue failed";
        toast.error(msg);
      } finally {
        setIssuing(false);
      }
    },
    [issuing, load],
  );

  const handleRevoke = useCallback(
    async (row: ApiKeyRow) => {
      if (row.revoked_at) return;
      if (
        !(await confirm({
          title: i18nT("Revoke this API key?"),
          description: defineText(
            '"{value0}" ({value1}…) will stop working immediately. This cannot be undone — you\'ll need to issue a new key if you still need programmatic access.',
            { value0: row.name, value1: row.key_prefix },
          ),
          // Default label is "Delete" which is semantically wrong
          // here — the backend preserves the row marked-revoked
          // (for audit trail), it does NOT delete. Explicit label
          // keeps the button verb matching the action.
          confirmLabel: i18nT("Revoke"),
        }))
      ) {
        return;
      }
      try {
        await apiFetch(`/api-keys/${row.id}`, { method: "DELETE" });
        toast.success(i18nT("Key revoked"));
        load();
      } catch (err) {
        const msg =
          err instanceof ApiRequestError
            ? err.message
            : err instanceof Error
              ? err.message
              : "Revoke failed";
        toast.error(msg);
      }
    },
    [confirm, i18nT, load],
  );

  const handleMergeGrant = useCallback(
    async (row: ApiKeyRow, allow: boolean) => {
      if (
        allow &&
        !(await confirm({
          title: i18nT("Allow this key to merge into Main?"),
          description: defineText(
            'Agents using "{value0}" ({value1}…) will be able to run Check & merge on branches in the key\'s projects, with the same checks and verification as the Lodge app.',
            { value0: row.name, value1: row.key_prefix },
          ),
          confirmLabel: i18nT("Allow merging"),
        }))
      ) {
        return;
      }
      const scopes = allow
        ? [...row.scopes, MERGE_SCOPE]
        : row.scopes.filter((scope) => scope !== MERGE_SCOPE);
      try {
        await apiFetch(`/api-keys/${row.id}/scopes`, {
          method: "PATCH",
          body: JSON.stringify({ scopes }),
        });
        toast.success(
          allow ? i18nT("Merging allowed") : i18nT("Merging removed"),
        );
        load();
      } catch (err) {
        toast.error(
          err instanceof Error ? err.message : i18nT("Update failed"),
        );
      }
    },
    [confirm, i18nT, load],
  );

  const handleCopy = useCallback(
    async (text: string) => {
      try {
        await navigator.clipboard.writeText(text);
        setCopied(true);
        setTimeout(() => setCopied(false), 2000);
      } catch {
        toast.error(i18nT("Copy failed — select the value manually."));
      }
    },
    [i18nT],
  );

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconKey className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("API Keys")}
          </h1>
        </div>
        <div className="flex items-center gap-2">
          <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <input
              type="checkbox"
              checked={includeRevoked}
              onChange={(e) => setIncludeRevoked(e.target.checked)}
            />
            {i18nT("Show revoked")}
          </label>
          <button
            onClick={load}
            disabled={loading}
            className="border-border hover:bg-surface-hover flex items-center gap-1 rounded border px-2 py-1 text-xs disabled:opacity-50"
          >
            <IconRefresh size={12} className={loading ? "animate-spin" : ""} />
            {i18nT("Refresh")}
          </button>
          <Button
            size="sm"
            onClick={() => setIssueOpen(true)}
            data-testid="issue-api-key"
          >
            <IconPlus className="mr-1 h-3.5 w-3.5" /> {i18nT("New key")}
          </Button>
        </div>
      </div>
      <Separator />

      {error && (
        <div className="border-destructive/30 bg-destructive/10 text-destructive m-3 rounded border px-3 py-2 text-xs">
          {error}
        </div>
      )}

      <div className="flex-1 overflow-auto p-3">
        {loading && rows.length === 0 && (
          <div className="py-10 text-center text-sm text-muted-foreground">
            {i18nT("Loading…")}
          </div>
        )}
        {!loading && rows.length === 0 && !error && (
          <div className="py-10 text-center text-sm text-muted-foreground">
            {i18nT('No API keys yet. Click "New key" to issue one.')}
          </div>
        )}
        {rows.length > 0 && (
          <table className="w-full text-sm" data-testid="api-keys-table">
            <thead>
              <tr className="border-b border-border text-xs uppercase tracking-wide text-muted-foreground">
                <th className="py-2 pr-3 text-left font-medium">
                  {i18nT("Name")}
                </th>
                <th className="py-2 pr-3 text-left font-medium">
                  {i18nT("Prefix")}
                </th>
                <th className="py-2 pr-3 text-left font-medium">
                  {i18nT("Projects")}
                </th>
                <th className="py-2 pr-3 text-left font-medium">
                  {i18nT("Scopes")}
                </th>
                <th className="py-2 pr-3 text-left font-medium">
                  {i18nT("Merge to Main")}
                </th>
                <th className="py-2 pr-3 text-left font-medium">
                  {i18nT("Created")}
                </th>
                <th className="py-2 pr-3 text-left font-medium">
                  {i18nT("Last used")}
                </th>
                <th className="py-2 pr-3 text-left font-medium">
                  {i18nT("Expires")}
                </th>
                <th className="py-2 pr-3 text-left font-medium">
                  {i18nT("Status")}
                </th>
                <th className="py-2 text-right font-medium"></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const revoked = row.revoked_at !== null;
                return (
                  <tr
                    key={row.id}
                    data-testid={`api-key-row-${row.id}`}
                    className={`border-b border-border ${revoked ? "text-muted-foreground" : ""}`}
                  >
                    <td className="py-2 pr-3 font-medium text-foreground">
                      {row.name}
                    </td>
                    <td className="py-2 pr-3 font-mono text-xs">
                      {row.key_prefix}…
                    </td>
                    <td className="py-2 pr-3 text-xs">
                      {row.project_ids === null
                        ? i18nT("All")
                        : row.project_ids.length}
                    </td>
                    <td className="py-2 pr-3 text-xs">
                      {row.scopes.length || i18nT("None")}
                    </td>
                    <td className="py-2 pr-3 text-xs">
                      <input
                        type="checkbox"
                        checked={row.scopes.includes(MERGE_SCOPE)}
                        disabled={revoked}
                        onChange={(event) =>
                          handleMergeGrant(row, event.target.checked)
                        }
                        aria-label={i18nT(
                          'Allow "{value0}" to merge branches into Main',
                          { value0: row.name },
                        )}
                        data-testid={`merge-grant-${row.id}`}
                      />
                    </td>
                    <td className="py-2 pr-3 text-xs">
                      {new Date(row.created_at).toLocaleString(
                        getActiveLocale(),
                      )}
                    </td>
                    <td className="py-2 pr-3 text-xs">
                      {row.last_used_at
                        ? new Date(row.last_used_at).toLocaleString(
                            getActiveLocale(),
                          )
                        : "—"}
                    </td>
                    <td className="py-2 pr-3 text-xs">
                      {row.expires_at
                        ? new Date(row.expires_at).toLocaleDateString(
                            getActiveLocale(),
                          )
                        : i18nT("Never")}
                    </td>
                    <td className="py-2 pr-3 text-xs">
                      {revoked ? (
                        <span className="text-muted-foreground">
                          {i18nT("Revoked")}
                        </span>
                      ) : (
                        <span className="text-emerald-600">
                          {i18nT("Active")}
                        </span>
                      )}
                    </td>
                    <td className="py-2 text-right">
                      {!revoked && (
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => handleRevoke(row)}
                          data-testid={`revoke-${row.id}`}
                        >
                          <IconTrash className="h-3.5 w-3.5" />
                        </Button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      <ApiKeyIssueDialog
        open={issueOpen}
        issuing={issuing}
        onOpenChange={setIssueOpen}
        onIssue={handleIssue}
      />

      <Dialog
        open={issued !== null}
        onOpenChange={(o) => {
          if (!o) setIssued(null);
        }}
      >
        <DialogContent data-testid="issued-api-key-dialog">
          <DialogHeader>
            <DialogTitle>{i18nT("Save this key now")}</DialogTitle>
            <DialogDescription>
              {i18nT("It will not be shown again.")}
            </DialogDescription>
          </DialogHeader>
          <div className="border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300 flex items-start gap-2 rounded border p-3 text-xs">
            <IconAlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>
              {i18nRich(
                "This is the<tag0>{value0}</tag0> the full key will be shown. The server stores a hash, not the plaintext — if you lose this value you'll need to issue a new key.",
                {
                  value0: i18nT("only time"),
                  tag0: (chunks) => <strong key="only-time">{chunks}</strong>,
                },
              )}
            </span>
          </div>
          {issued && (
            <div className="space-y-2">
              <div className="text-xs text-muted-foreground">
                {i18nT("Name:")}
                <span className="text-foreground">{issued.name}</span>
              </div>
              <div className="flex items-center gap-2">
                <code
                  className="bg-muted flex-1 break-all rounded px-2 py-1.5 text-xs font-mono"
                  data-testid="issued-plaintext"
                >
                  {issued.plaintext}
                </code>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => handleCopy(issued.plaintext)}
                  data-testid="copy-plaintext"
                >
                  {copied ? (
                    <IconCheck className="h-3.5 w-3.5" />
                  ) : (
                    <IconCopy className="h-3.5 w-3.5" />
                  )}
                  {copied ? i18nT("Copied") : i18nT("Copy")}
                </Button>
              </div>
            </div>
          )}
          <DialogFooter>
            <Button
              onClick={() => setIssued(null)}
              data-testid="dismiss-issued"
            >
              {i18nT("I've saved it")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
