import { useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import { FIELD_CLASS } from "./fieldStyles";
import {
  inviteToProject,
  isValidEmail,
  type InviteOutcome,
  type InviteRole,
} from "./inviteMember";

interface InviteFormProps {
  projectId: string;
  initialEmail?: string;
  initialRole?: InviteRole;
  /** False when seats are used up or the person may not add users. */
  disabled?: boolean;
  submitLabel?: string;
  onInvited: (outcome: InviteOutcome) => void | Promise<void>;
}

/** Invite one person by email with a project role. */
export function InviteForm({
  projectId,
  initialEmail = "",
  initialRole = "member",
  disabled = false,
  submitLabel,
  onInvited,
}: InviteFormProps) {
  const { t: i18nT } = useI18n();
  const [email, setEmail] = useState(initialEmail);
  const [role, setRole] = useState<InviteRole>(initialRole);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<InviteOutcome | null>(null);
  const [copied, setCopied] = useState(false);

  const valid = isValidEmail(email);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || disabled) return;
    if (!valid) {
      setError(i18nT("Enter a valid email address"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const result = await inviteToProject(projectId, email, role);
      setOutcome(result);
      setEmail("");
      await onInvited(result);
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : i18nT("Could not invite them"),
      );
    } finally {
      setBusy(false);
    }
  }

  async function copyLink(url: string) {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  return (
    <div className="flex min-w-0 flex-col gap-2">
      <form
        onSubmit={submit}
        className="flex min-w-0 flex-wrap items-end gap-2"
      >
        <label className="flex min-w-48 flex-1 flex-col gap-1 text-xs text-muted-foreground">
          {i18nT("Email")}
          <Input
            type="email"
            value={email}
            disabled={disabled || busy}
            onChange={(event) => {
              setEmail(event.target.value);
              setError(null);
            }}
            placeholder={i18nT("name@company.com")}
            className="h-8"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-muted-foreground">
          {i18nT("Role")}
          <select
            value={role}
            disabled={disabled || busy}
            onChange={(event) => setRole(event.target.value as InviteRole)}
            className={`${FIELD_CLASS} h-8 py-0`}
          >
            <option value="member">{i18nT("Member")}</option>
            <option value="admin">{i18nT("Admin")}</option>
          </select>
        </label>
        <Button type="submit" size="sm" disabled={busy || disabled}>
          {busy ? i18nT("Inviting") : (submitLabel ?? i18nT("Invite"))}
        </Button>
      </form>
      {error ? (
        <div role="alert" className="break-words text-xs text-destructive">
          {error}
        </div>
      ) : null}
      {outcome ? (
        <div role="status" className="flex flex-col gap-1 text-xs">
          <span className="break-words">
            {outcome.existingAccount
              ? i18nT("{value0} was added to the project.", {
                  value0: outcome.email,
                })
              : outcome.emailSent
                ? i18nT("Setup link emailed to {value0}.", {
                    value0: outcome.email,
                  })
                : i18nT("{value0} was added. Send them this setup link.", {
                    value0: outcome.email,
                  })}
          </span>
          {outcome.setupUrl ? (
            <div className="flex min-w-0 items-center gap-2">
              <code className="min-w-0 flex-1 break-all rounded bg-muted px-1.5 py-1 font-mono">
                {outcome.setupUrl}
              </code>
              <Button
                type="button"
                size="xs"
                variant="outline"
                onClick={() => void copyLink(outcome.setupUrl as string)}
              >
                {copied ? i18nT("Copied") : i18nT("Copy link")}
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
