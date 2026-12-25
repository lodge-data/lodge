import { IconCheck, IconPlus, IconX } from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { ApiRequestError, apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { AssetInfoSection } from "@/modules/asset-info/AssetInfoLayout";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { nativeSelectCls } from "@/modules/custom-fields/styles";
import { formatTimestamp } from "@/lib/formatTimestamp";
import { useConfirm } from "@/providers/ConfirmProvider";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

/** Mirrors backend/models/document_consent.py:DocumentConsentRead. */
interface DocumentConsent {
  id: string;
  document_id: string;
  subject_identifier: string | null;
  basis: string;
  granted_at: string;
  revoked_at: string | null;
  revocation_reason: string | null;
  notes: string | null;
  created_by: string | null;
  created_at: string;
  updated_at: string;
}

interface Props {
  documentId: string | undefined;
}

/** Common values from the IRB consent_basis enum. The backend
 * accepts any non-blank string so the dropdown is "common values
 * + Other → free text" rather than a strict enum, matching the
 * service-layer comment that calls the field free-form. */
const COMMON_BASES = [
  "InformedConsent",
  "WaiverOfConsent",
  "PublicData",
  "Deidentified",
  "BroadConsent",
  "Other",
] as const;

interface CreateForm {
  basis: string;
  basis_other: string;
  subject_identifier: string;
  notes: string;
}

const EMPTY_FORM: CreateForm = {
  basis: "InformedConsent",
  basis_other: "",
  subject_identifier: "",
  notes: "",
};

/** Researcher-facing consent section. Mounted on the document info
 * page below the lineage/quality blocks. The backend gate
 * (verify_document_consent_active) blocks document content reads
 * when ANY revoked consent row exists for the document, so the UI
 * surfaces both the active and revoked rows so the researcher can
 * see why a read might be blocked.
 *
 * Hides itself silently if the caller lacks viewer access on the
 * document (404 from the backend) — the document info page itself
 * would 404 in that case anyway, but this guard keeps the
 * component safe to drop into other contexts later. */
export function DocumentConsentSection({ documentId }: Props) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [rows, setRows] = useState<DocumentConsent[]>([]);
  const [state, setState] = useState<
    "loading" | "ready" | "forbidden" | "error"
  >("loading");
  const [error, setError] = useState<string | null>(null);
  const [showAdd, setShowAdd] = useState(false);
  const [form, setForm] = useState<CreateForm>(EMPTY_FORM);
  const [submitting, setSubmitting] = useState(false);
  const [revokeTarget, setRevokeTarget] = useState<DocumentConsent | null>(
    null,
  );
  const [revokeReason, setRevokeReason] = useState("");

  const refresh = useCallback(async () => {
    if (!documentId) {
      setState("loading");
      return;
    }
    setError(null);
    try {
      const data = await apiFetch<DocumentConsent[]>(
        `/documents/${documentId}/consents`,
      );
      // Newest-granted first so the operator sees recent activity
      // before historical context.
      data.sort((a, b) => b.granted_at.localeCompare(a.granted_at));
      setRows(data);
      setState("ready");
    } catch (e) {
      if (e instanceof ApiRequestError && e.status === 404) {
        setState("forbidden");
        return;
      }
      setError(
        e instanceof Error ? e.message : defineSourceText("Failed to load"),
      );
      setState("error");
    }
  }, [documentId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const submitGrant = async () => {
    if (!documentId) return;
    const basis = form.basis === "Other" ? form.basis_other.trim() : form.basis;
    if (!basis) {
      setError(defineSourceText("Pick or type a basis"));
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await apiFetch(`/documents/${documentId}/consents`, {
        method: "POST",
        body: JSON.stringify({
          basis,
          subject_identifier: form.subject_identifier.trim() || null,
          notes: form.notes.trim() || null,
        }),
      });
      toast.success(i18nT("Consent recorded"));
      setForm(EMPTY_FORM);
      setShowAdd(false);
      await refresh();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Grant failed"),
      );
    } finally {
      setSubmitting(false);
    }
  };

  const openRevokeDialog = (row: DocumentConsent) => {
    setRevokeTarget(row);
    setRevokeReason("");
  };

  const submitRevoke = async () => {
    if (!documentId || !revokeTarget) return;
    const targetId = revokeTarget.id;
    const reason = revokeReason.trim();
    setRevokeTarget(null);
    setRevokeReason("");
    try {
      await apiFetch(`/documents/${documentId}/consents/${targetId}/revoke`, {
        method: "POST",
        body: JSON.stringify({ reason: reason || null }),
      });
      toast.success(i18nT("Consent revoked"));
      await refresh();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Revoke failed"));
    }
  };

  const onReinstate = async (row: DocumentConsent) => {
    if (!documentId) return;
    // Re-granting an already-existing (document, subject) row
    // updates in place via the service-layer's idempotency contract
    // and CLEARS the revoked_at timestamp, which is exactly the
    // "reinstate" semantic the operator wants.
    if (
      !(await confirm({
        title: i18nT("Reinstate this consent?"),
        description: defineText(
          'Re-grant the previously revoked consent for "{value0}". The revocation history is cleared on the row but the chain audit log retains the original revoke event.',
          { value0: row.subject_identifier ?? "bulk consent" },
        ),
        confirmLabel: i18nT("Reinstate"),
        variant: "default",
      }))
    ) {
      return;
    }
    try {
      await apiFetch(`/documents/${documentId}/consents`, {
        method: "POST",
        body: JSON.stringify({
          basis: row.basis,
          subject_identifier: row.subject_identifier,
          notes: row.notes,
        }),
      });
      toast.success(i18nT("Consent reinstated"));
      await refresh();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Reinstate failed"),
      );
    }
  };

  if (state === "forbidden") return null;

  const activeCount = rows.filter((r) => !r.revoked_at).length;
  const revokedCount = rows.length - activeCount;

  return (
    <AssetInfoSection
      title={i18nT("Consent")}
      action={
        <Button
          size="sm"
          variant="outline"
          onClick={() => setShowAdd((v) => !v)}
          disabled={state !== "ready"}
        >
          <IconPlus size={14} className="mr-1" />
          {i18nRich("Record consent")}
        </Button>
      }
    >
      <div className="space-y-3 text-xs leading-5">
        {revokedCount > 0 ? (
          <p className="text-destructive" role="status">
            {i18nT(
              "Revoked consent blocks access to this document. Reinstate consent to restore access.",
            )}
          </p>
        ) : null}

        {error && (
          <div className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
            {error}
          </div>
        )}

        {showAdd && (
          <div className="rounded border border-border bg-muted/30 p-3">
            <div className="grid gap-2 sm:grid-cols-2">
              <label className="flex flex-col gap-1 text-xs">
                <span className="text-muted-foreground">{i18nT("Basis")}</span>
                <select
                  className={nativeSelectCls}
                  value={form.basis}
                  onChange={(e) =>
                    setForm((f) => ({ ...f, basis: e.target.value }))
                  }
                >
                  {COMMON_BASES.map((b) => (
                    <option key={b} value={b}>
                      {b}
                    </option>
                  ))}
                </select>
              </label>
              {form.basis === "Other" && (
                <label className="flex flex-col gap-1 text-xs">
                  <span className="text-muted-foreground">
                    {i18nT("Other (free text)")}
                  </span>
                  <Input
                    value={form.basis_other}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, basis_other: e.target.value }))
                    }
                    placeholder={i18nT("e.g. WaiverGranted-IRB-2026-001")}
                    maxLength={64}
                  />
                </label>
              )}
              <label className="flex flex-col gap-1 text-xs">
                <span className="text-muted-foreground">
                  {i18nT(
                    "Subject identifier (optional — leave blank for bulk consent)",
                  )}
                </span>
                <Input
                  value={form.subject_identifier}
                  onChange={(e) =>
                    setForm((f) => ({
                      ...f,
                      subject_identifier: e.target.value,
                    }))
                  }
                  placeholder={i18nT("P-042")}
                  maxLength={256}
                />
              </label>
              <label className="col-span-full flex flex-col gap-1 text-xs">
                <span className="text-muted-foreground">
                  {i18nT("Notes (optional)")}
                </span>
                <Input
                  value={form.notes}
                  onChange={(e) =>
                    setForm((f) => ({ ...f, notes: e.target.value }))
                  }
                  placeholder={i18nT("Date signed, form version, etc.")}
                  maxLength={2048}
                />
              </label>
            </div>
            <div className="mt-3 flex justify-end gap-2">
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setShowAdd(false);
                  setForm(EMPTY_FORM);
                  setError(null);
                }}
              >
                {i18nT("Cancel")}
              </Button>
              <Button size="sm" onClick={submitGrant} disabled={submitting}>
                {submitting ? i18nT("Recording…") : i18nT("Record")}
              </Button>
            </div>
          </div>
        )}

        {state === "loading" && (
          <div className="text-xs text-muted-foreground">
            {i18nT("Loading…")}
          </div>
        )}
        {state === "ready" && rows.length === 0 && !showAdd && (
          <div className="rounded border border-border bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
            {i18nT(
              "No consent recorded. Access is governed by project permissions.",
            )}
          </div>
        )}
        {state === "ready" && rows.length > 0 && (
          <>
            <div className="flex gap-3 text-xs text-muted-foreground">
              <span className="inline-flex items-center gap-1">
                <IconCheck size={12} className="text-emerald-600" />
                {i18nT("{value0} active", { value0: activeCount })}
              </span>
              {revokedCount > 0 && (
                <span className="inline-flex items-center gap-1">
                  <IconX size={12} className="text-destructive" />
                  {i18nRich("{value0} revoked", { value0: revokedCount })}
                </span>
              )}
            </div>
            <ul className="max-h-[14rem] divide-y divide-border overflow-auto rounded border border-border">
              {rows.map((r) => (
                <ConsentRow
                  key={r.id}
                  row={r}
                  onRevoke={() => openRevokeDialog(r)}
                  onReinstate={() => onReinstate(r)}
                />
              ))}
            </ul>
          </>
        )}
      </div>

      <Dialog
        open={revokeTarget !== null}
        onOpenChange={(o) => {
          if (!o) {
            setRevokeTarget(null);
            setRevokeReason("");
          }
        }}
      >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>
              {i18nRich("Revoke consent for {value0}?", {
                value0:
                  revokeTarget?.subject_identifier ?? i18nT("bulk consent"),
              })}
            </DialogTitle>
          </DialogHeader>
          <p className="text-xs text-muted-foreground">
            {i18nT("Optional reason — stored on the row alongside the")}
            <code className="mx-1">{i18nT("revoked_at")}</code>{" "}
            {i18nT(
              "timestamp. Not written to the audit chain (the chain only records that a revoke happened).",
            )}
          </p>
          <Input
            value={revokeReason}
            onChange={(e) => setRevokeReason(e.target.value)}
            placeholder={i18nT("e.g. Subject withdrew consent at re-contact")}
            maxLength={512}
            autoFocus
          />
          <DialogFooter>
            <Button
              variant="ghost"
              onClick={() => {
                setRevokeTarget(null);
                setRevokeReason("");
              }}
            >
              {i18nT("Cancel")}
            </Button>
            <Button variant="destructive" onClick={submitRevoke}>
              {i18nT("Revoke")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </AssetInfoSection>
  );
}

interface ConsentRowProps {
  row: DocumentConsent;
  onRevoke: () => void;
  onReinstate: () => void;
}

function ConsentRow({ row, onRevoke, onReinstate }: ConsentRowProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const isRevoked = row.revoked_at !== null;
  return (
    <li className="flex flex-col gap-1 px-3 py-2 text-sm sm:flex-row sm:items-center sm:justify-between">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className="font-medium">
            {row.subject_identifier ?? i18nT("Bulk consent")}
          </span>
          <span
            className={`inline-flex items-center rounded border px-2 py-0.5 text-xs font-medium ${
              isRevoked
                ? "border-destructive/30 bg-destructive/10 text-destructive"
                : "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400"
            }`}
          >
            {isRevoked ? i18nT("Revoked") : i18nT("Active")}
          </span>
          <span className="text-xs text-muted-foreground">{row.basis}</span>
        </div>
        <div className="text-xs text-muted-foreground">
          {i18nRich("Granted {value0}", {
            value0: formatTimestamp(row.granted_at),
          })}
          {row.revoked_at && (
            <>
              {i18nT("· Revoked")}
              {formatTimestamp(row.revoked_at)}
              {row.revocation_reason && (
                <span className="italic"> — {row.revocation_reason}</span>
              )}
            </>
          )}
        </div>
        {row.notes && (
          <div className="text-xs text-muted-foreground">{row.notes}</div>
        )}
      </div>
      <div className="flex shrink-0 gap-1">
        {isRevoked ? (
          <Button size="sm" variant="ghost" onClick={onReinstate}>
            {i18nT("Reinstate")}
          </Button>
        ) : (
          <Button size="sm" variant="ghost" onClick={onRevoke}>
            {i18nT("Revoke")}
          </Button>
        )}
      </div>
    </li>
  );
}
