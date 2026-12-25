/**
 * Branch + checkout control surface for a DataTable.
 *
 * Lifts the QDA ``VersionControlSidebar`` shape but trims to the
 * primitives this surface supports:
 *
 *  - List branches (default-first, archived hidden by default)
 *  - Create a new branch off the current checkout's transaction
 *  - Switch the calling user's checkout to a different branch
 *  - Reset to the synthetic default (DELETE /checkout)
 *  - Recent transactions list with a "view this commit" pin
 *
 * Merge / diff / conflict resolution are intentionally out of scope
 * here — those workflows live elsewhere. Time-travel into a specific
 * commit IS supported: the checkout endpoint accepts an optional
 * ``transaction_id`` so the sidebar can show historical commits and
 * let the user pin one.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  IconAlertTriangle,
  IconArchive,
  IconArchiveOff,
  IconArrowBack,
  IconClock,
  IconGitBranch,
  IconLoader2,
  IconPlus,
} from "@tabler/icons-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { handoffWheelAtBoundary } from "@/lib/scrollChain";
import {
  archiveTableBranch,
  clearTableCheckout,
  createTableBranch,
  getTableCheckout,
  listTableBranches,
  listTableTransactions,
  setTableCheckout,
  unarchiveTableBranch,
  type DataTableBranchRead,
  type DataTableCheckoutRead,
  type DataTableTransactionRead,
} from "./api";
import { useI18n } from "@/lib/i18n";

import { TableTransactionList } from "./TableTransactionList";

interface BranchControlSectionProps {
  tableId: string;
}

const SHORT_ID_LEN = 8;

function shortId(id: string | null | undefined): string {
  if (!id) return "—";
  return id.slice(0, SHORT_ID_LEN);
}

export function BranchControlSection({ tableId }: BranchControlSectionProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [branches, setBranches] = useState<DataTableBranchRead[] | null>(null);
  const [checkout, setCheckout] = useState<DataTableCheckoutRead | null>(null);
  const [transactions, setTransactions] = useState<
    DataTableTransactionRead[] | null
  >(null);
  const [error, setError] = useState<string | null>(null);
  const [includeArchived, setIncludeArchived] = useState(false);
  const [creating, setCreating] = useState(false);
  const [newBranchName, setNewBranchName] = useState("");
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const reload = useCallback(() => setReloadKey((k) => k + 1), []);

  useEffect(() => {
    let cancelled = false;
    setError(null);
    setBranches(null);
    setCheckout(null);
    setTransactions(null);
    Promise.all([
      listTableBranches(tableId, { includeArchived }),
      getTableCheckout(tableId),
      listTableTransactions(tableId, { limit: 20 }),
    ])
      .then(([branchRows, co, txns]) => {
        if (cancelled) return;
        setBranches(branchRows);
        setCheckout(co);
        setTransactions(txns);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [tableId, includeArchived, reloadKey]);

  const handleCreateBranch = useCallback(async () => {
    const name = newBranchName.trim();
    if (!name) return;
    setBusyKey("create");
    try {
      // Branch off the current checkout's transaction so the new
      // branch shares history with whatever the user is reading.
      // ``from_transaction_id=null`` falls back to the default
      // branch's head, matching the branches endpoint contract.
      const fromTxn = checkout?.transaction_id ?? undefined;
      await createTableBranch(tableId, {
        name,
        from_transaction_id: fromTxn,
      });
      setNewBranchName("");
      setCreating(false);
      reload();
      toast.success(i18nT('Branch "{value0}" created', { value0: name }));
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to create branch"),
      );
    } finally {
      setBusyKey(null);
    }
  }, [newBranchName, checkout?.transaction_id, tableId, reload, i18nT]);

  const handleSwitchToBranch = useCallback(
    async (branch: DataTableBranchRead) => {
      setBusyKey(`switch:${branch.id}`);
      try {
        await setTableCheckout(tableId, { branch_id: branch.id });
        reload();
        toast.success(i18nT('Switched to "{value0}"', { value0: branch.name }));
      } catch (err) {
        toast.error(
          err instanceof Error ? err.message : i18nT("Failed to switch branch"),
        );
      } finally {
        setBusyKey(null);
      }
    },
    [tableId, reload, i18nT],
  );

  const handlePinTransaction = useCallback(
    async (txnId: string) => {
      if (!checkout) return;
      setBusyKey(`pin:${txnId}`);
      try {
        await setTableCheckout(tableId, {
          branch_id: checkout.branch_id,
          transaction_id: txnId,
        });
        reload();
        toast.success(i18nT("Pinned to historical commit"));
      } catch (err) {
        toast.error(
          err instanceof Error ? err.message : i18nT("Failed to pin commit"),
        );
      } finally {
        setBusyKey(null);
      }
    },
    [checkout, tableId, reload, i18nT],
  );

  const handleResetCheckout = useCallback(async () => {
    setBusyKey("reset");
    try {
      await clearTableCheckout(tableId);
      reload();
      toast.success(i18nT("Reset to default branch"));
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to reset"),
      );
    } finally {
      setBusyKey(null);
    }
  }, [tableId, reload, i18nT]);

  const handleArchiveBranch = useCallback(
    async (branch: DataTableBranchRead) => {
      setBusyKey(`archive:${branch.id}`);
      try {
        await archiveTableBranch(tableId, branch.id);
        reload();
        toast.success(
          i18nT('Branch "{value0}" archived', { value0: branch.name }),
        );
      } catch (err) {
        toast.error(
          err instanceof Error
            ? err.message
            : i18nT("Failed to archive branch"),
        );
      } finally {
        setBusyKey(null);
      }
    },
    [tableId, reload, i18nT],
  );

  const handleUnarchiveBranch = useCallback(
    async (branch: DataTableBranchRead) => {
      setBusyKey(`unarchive:${branch.id}`);
      try {
        await unarchiveTableBranch(tableId, branch.id);
        reload();
        toast.success(
          i18nT('Branch "{value0}" restored', { value0: branch.name }),
        );
      } catch (err) {
        toast.error(
          err instanceof Error
            ? err.message
            : i18nT("Failed to unarchive branch"),
        );
      } finally {
        setBusyKey(null);
      }
    },
    [tableId, reload, i18nT],
  );

  const checkoutLine = useMemo(() => {
    if (!checkout) return null;
    const detached =
      checkout.status === "detached" && checkout.transaction_id !== null;
    return (
      <div
        className="flex items-center gap-2 text-xs"
        data-testid="branch-checkout-line"
      >
        <IconGitBranch className="h-3.5 w-3.5 text-muted-foreground" />
        <span className="font-medium">{checkout.branch_name}</span>
        {detached ? (
          <span
            className="rounded bg-amber-500/10 px-1.5 py-0.5 text-amber-700 dark:text-amber-400"
            title={i18nT("Pinned at transaction {value0}", {
              value0: checkout.transaction_id,
            })}
          >
            {i18nRich("viewing as of {value0}", {
              value0: shortId(checkout.transaction_id),
            })}
          </span>
        ) : null}
        {checkout.synthetic ? (
          <span className="text-muted-foreground">{i18nT("(default)")}</span>
        ) : null}
        {!checkout.synthetic ? (
          <Button
            variant="ghost"
            size="xs"
            onClick={handleResetCheckout}
            disabled={busyKey === "reset"}
            title={i18nT(
              "Drop the explicit checkout; fall back to the default branch",
            )}
            data-testid="branch-reset-checkout"
          >
            <IconArrowBack className="h-3 w-3" />
            {i18nRich("Reset")}
          </Button>
        ) : null}
      </div>
    );
  }, [checkout, busyKey, handleResetCheckout, i18nRich, i18nT]);

  if (error) {
    return (
      <section className="mt-6 rounded border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive">
        <div className="flex items-center gap-2">
          <IconAlertTriangle className="h-4 w-4" />
          {i18nT("Failed to load branches: {value0}", { value0: error })}
        </div>
      </section>
    );
  }

  if (branches === null || checkout === null || transactions === null) {
    return (
      <section className="mt-6 flex items-center gap-2 text-xs text-muted-foreground">
        <IconLoader2 className="h-4 w-4 animate-spin" />
        {i18nRich("Loading branches…")}
      </section>
    );
  }

  return (
    <section
      className="mt-6 max-h-[32rem] overflow-auto rounded border border-border bg-card p-3"
      data-testid="branch-control-section"
      onWheel={handoffWheelAtBoundary}
    >
      <header className="mb-2 flex items-center justify-between">
        <div className="flex items-center gap-2 text-sm font-medium">
          <IconGitBranch className="h-4 w-4" />
          {i18nRich("Branches")}
        </div>
        <div className="flex items-center gap-2">
          <label className="flex items-center gap-1 text-xs text-muted-foreground">
            <input
              type="checkbox"
              checked={includeArchived}
              onChange={(e) => setIncludeArchived(e.target.checked)}
              data-testid="branch-include-archived"
            />
            {i18nT("Archived")}
          </label>
          <Button
            variant="ghost"
            size="xs"
            onClick={() => setCreating((c) => !c)}
            data-testid="branch-create-toggle"
          >
            <IconPlus className="h-3 w-3" />
            {i18nT("New branch")}
          </Button>
        </div>
      </header>

      {checkoutLine}

      {creating ? (
        <div className="mt-3 flex items-center gap-2">
          <Input
            value={newBranchName}
            onChange={(e) => setNewBranchName(e.target.value)}
            placeholder={i18nT("branch-name")}
            className="h-7 text-xs"
            data-testid="branch-name-input"
            disabled={busyKey === "create"}
          />
          <Button
            variant="default"
            size="xs"
            onClick={handleCreateBranch}
            disabled={busyKey === "create" || newBranchName.trim().length === 0}
            data-testid="branch-create-submit"
          >
            {busyKey === "create" ? (
              <IconLoader2 className="h-3 w-3 animate-spin" />
            ) : null}{" "}
            {i18nT("{value0} Create", { value0: " " })}
          </Button>
          <Button
            variant="ghost"
            size="xs"
            onClick={() => {
              setCreating(false);
              setNewBranchName("");
            }}
          >
            {i18nT("Cancel")}
          </Button>
        </div>
      ) : null}

      <ul className="mt-3 space-y-1">
        {branches.length === 0 ? (
          <li className="text-xs text-muted-foreground">
            {i18nT("No branches yet.")}
          </li>
        ) : null}
        {branches.map((b) => {
          const isActive = b.id === checkout.branch_id;
          const isArchived = b.archived_at !== null;
          return (
            <li
              key={b.id}
              className="flex items-center gap-2 rounded px-2 py-1 text-xs hover:bg-surface-hover"
              data-testid={`branch-row-${b.id}`}
            >
              <IconGitBranch
                className={
                  isActive
                    ? "h-3 w-3 text-primary"
                    : "h-3 w-3 text-muted-foreground"
                }
              />
              <span className={isActive ? "font-semibold" : ""}>{b.name}</span>
              {b.is_default ? (
                <span className="text-muted-foreground">
                  {i18nT("(default)")}
                </span>
              ) : null}
              {isArchived ? (
                <span className="rounded bg-muted px-1 text-muted-foreground">
                  {i18nT("archived")}
                </span>
              ) : null}
              <span className="ml-auto font-mono text-caption text-muted-foreground">
                {shortId(b.head_transaction_id)}
              </span>
              {!isActive && !isArchived ? (
                <Button
                  variant="ghost"
                  size="xs"
                  onClick={() => handleSwitchToBranch(b)}
                  disabled={busyKey === `switch:${b.id}`}
                  data-testid={`branch-switch-${b.id}`}
                >
                  {i18nT("Switch")}
                </Button>
              ) : null}
              {!b.is_default && !isArchived ? (
                <Button
                  variant="ghost"
                  size="xs"
                  onClick={() => handleArchiveBranch(b)}
                  disabled={busyKey === `archive:${b.id}`}
                  title={i18nT("Archive branch")}
                >
                  <IconArchive className="h-3 w-3" />
                </Button>
              ) : null}
              {isArchived ? (
                <Button
                  variant="ghost"
                  size="xs"
                  onClick={() => handleUnarchiveBranch(b)}
                  disabled={busyKey === `unarchive:${b.id}`}
                  title={i18nT("Restore branch")}
                >
                  <IconArchiveOff className="h-3 w-3" />
                </Button>
              ) : null}
            </li>
          );
        })}
      </ul>

      <header className="mt-4 mb-1 flex items-center gap-2 text-xs font-medium text-muted-foreground">
        <IconClock className="h-3.5 w-3.5" />
        {i18nT("Recent commits")}
      </header>
      <TableTransactionList
        transactions={transactions}
        transactionId={checkout.transaction_id}
        busyKey={busyKey}
        onPin={handlePinTransaction}
      />
    </section>
  );
}
