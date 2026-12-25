import { IconCopy, IconMailPlus } from "@tabler/icons-react";
import { useState } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { defineSourceText, useI18n } from "@/lib/i18n";
import type { Group } from "./AdminGroups";

/** Mirrors the fields of POST /admin/users this panel reads. */
interface InviteResult {
  email: string;
  password_setup_path: string | null;
  setup_email_sent: boolean;
  setup_email_error: string | null;
}

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

const looksLikeEmail = (value: string) => EMAIL.test(value.trim());

/**
 * Invite someone who has no account yet straight into the group. The account
 * and the membership are created together, so the person's first sign-in
 * already has the group's access and nothing else.
 */
export function GroupMemberInvite({
  email,
  hasAccount,
  group,
  isSystemAdmin,
  onInvited,
  onError,
}: {
  email: string;
  /** An existing account already matches ``email``; add it instead. */
  hasAccount: boolean;
  group: Group;
  isSystemAdmin: boolean;
  onInvited: () => Promise<void>;
  onError: (message: string) => void;
}) {
  const { t } = useI18n();
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<InviteResult | null>(null);
  const address = email.trim();

  const invite = async () => {
    setBusy(true);
    try {
      const response = await apiFetch<InviteResult>("/admin/users", {
        method: "POST",
        body: JSON.stringify({
          email: address,
          display_name: address.split("@")[0],
          ...(isSystemAdmin && group.tenant_id
            ? { tenant_id: group.tenant_id }
            : {}),
          group_ids: [group.id],
        }),
      });
      setResult(response);
      await onInvited();
    } catch (cause) {
      onError(
        cause instanceof Error
          ? cause.message
          : defineSourceText("Invite failed"),
      );
    } finally {
      setBusy(false);
    }
  };

  if (result) {
    const link = result.password_setup_path
      ? new URL(result.password_setup_path, window.location.origin).toString()
      : null;
    return (
      <div className="mt-2 space-y-2 rounded border border-border p-2 text-xs">
        <p>
          {result.setup_email_sent
            ? t("Invited {value0}. They received an email to set a password.", {
                value0: result.email,
              })
            : !link
              ? t("Added {value0}", { value0: result.email })
              : t("Invited {value0}. Send them this one-time setup link.", {
                value0: result.email,
              })}
        </p>
        {result.setup_email_error && (
          <p className="text-destructive">{result.setup_email_error}</p>
        )}
        {link && (
          <div className="flex min-w-0 items-center gap-2">
            <code className="min-w-0 flex-1 truncate rounded bg-muted px-2 py-1">
              {link}
            </code>
            <Button
              size="xs"
              variant="outline"
              onClick={() =>
                void navigator.clipboard
                  .writeText(link)
                  .then(() => toast.success(t("Setup link copied")))
              }
            >
              <IconCopy size={13} />
              {t("Copy")}
            </Button>
          </div>
        )}
        <Button size="xs" variant="ghost" onClick={() => setResult(null)}>
          {t("Done")}
        </Button>
      </div>
    );
  }

  if (!looksLikeEmail(address) || hasAccount) return null;

  return (
    <Button
      size="sm"
      variant="outline"
      className="mt-2 w-full justify-start"
      disabled={busy || !group.tenant_id}
      onClick={() => void invite()}
    >
      <IconMailPlus size={14} />
      <span className="min-w-0 truncate">
        {busy
          ? t("Inviting…")
          : t("Invite {value0} to {value1}", {
              value0: address,
              value1: group.name,
            })}
      </span>
    </Button>
  );
}
