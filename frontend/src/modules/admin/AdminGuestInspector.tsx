import {
  IconEdit,
  IconKeyOff,
  IconLink,
  IconLogout,
  IconMail,
  IconPlayerPause,
  IconPlayerPlay,
  IconTrash,
  IconUserPlus,
} from "@tabler/icons-react";
import { useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useConfirm } from "@/providers/ConfirmProvider";
import { useI18n } from "@/lib/i18n";
import { type GuestsApi, type GuestDetail } from "./adminGuestsApi";
import type { GuestOperation } from "./AdminGuestForms";
import { GuestApps } from "./AdminGuestApps";

export function GuestAction({
  label,
  onClick,
  children,
  disabled = false,
}: {
  label: string;
  onClick: () => void;
  children: ReactNode;
  disabled?: boolean;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="size-7 shrink-0"
          aria-label={label}
          onClick={onClick}
          disabled={disabled}
        >
          {children}
        </Button>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  );
}

export function GuestInspector({
  guestsApi,
  guest,
  manage,
  onOperation,
  onSaved,
  onRemoved,
}: {
  guestsApi: GuestsApi;
  guest: GuestDetail;
  manage: boolean;
  onOperation: (operation: GuestOperation) => void;
  onSaved: (guest: GuestDetail) => void;
  onRemoved: () => void;
}) {
  const { t } = useI18n();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = async (action: () => Promise<GuestDetail | void>) => {
    setBusy(true);
    setError("");
    try {
      const updated = await action();
      if (updated) onSaved(updated);
      else onRemoved();
    } catch (cause) {
      setError(String(cause));
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    if (
      await confirm({
        title: t("Remove guest?"),
        description: t(
          "Their sessions, record links and guest access will be removed.",
        ),
        confirmLabel: t("Remove"),
        variant: "destructive",
      })
    )
      void run(() => guestsApi.remove(guest.id));
  };
  const resetSignIn = async () => {
    if (
      await confirm({
        title: t("Reset sign-in?"),
        description: t(
          "This clears their password and authenticator and signs them out everywhere. They sign in next by an emailed link or Google and can choose a new password.",
        ),
        confirmLabel: t("Reset sign-in"),
        variant: "destructive",
      })
    )
      void run(() => guestsApi.resetSignIn(guest.id));
  };
  return (
    <div className="min-h-0 flex-1 overflow-y-auto text-xs">
      <div className="flex items-center gap-1 border-b px-2 py-1">
        <span className="min-w-0 flex-1 truncate text-muted-foreground">
          {guest.email ?? t("No verified email")}
        </span>
        {manage && (
          <>
            <GuestAction
              label={t("Edit guest")}
              onClick={() => onOperation("edit")}
              disabled={busy}
            >
              <IconEdit size={14} />
            </GuestAction>
            <GuestAction
              label={t("Send sign-in link")}
              onClick={() => onOperation("send")}
              disabled={busy || guest.status === "suspended"}
            >
              <IconMail size={14} />
            </GuestAction>
            <GuestAction
              label={t("End all guest sessions")}
              onClick={() => void run(() => guestsApi.signOut(guest.id))}
              disabled={busy}
            >
              <IconLogout size={14} />
            </GuestAction>
            <GuestAction
              label={t("Reset sign-in")}
              onClick={() => void resetSignIn()}
              disabled={busy}
            >
              <IconKeyOff size={14} />
            </GuestAction>
            <GuestAction
              label={
                guest.status === "suspended"
                  ? t("Reinstate guest")
                  : t("Suspend guest")
              }
              onClick={() =>
                guest.status === "suspended"
                  ? void run(() => guestsApi.reinstate(guest.id))
                  : onOperation("suspend")
              }
              disabled={busy}
            >
              {guest.status === "suspended" ? (
                <IconPlayerPlay size={14} />
              ) : (
                <IconPlayerPause size={14} />
              )}
            </GuestAction>
            <GuestAction
              label={t("Remove guest")}
              onClick={() => void remove()}
              disabled={busy}
            >
              <IconTrash size={14} />
            </GuestAction>
          </>
        )}
      </div>
      {error && (
        <p role="alert" className="p-3 text-destructive">
          {error}
        </p>
      )}
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 border-b p-3">
        <dt className="text-muted-foreground">{t("Status")}</dt>
        <dd>
          {guest.status === "active"
            ? t("Active")
            : guest.status === "invited"
              ? t("Invited")
              : t("Suspended")}
        </dd>
        <dt className="text-muted-foreground">{t("Minor")}</dt>
        <dd>{guest.is_minor ? t("Yes") : t("No")}</dd>
        <dt className="text-muted-foreground">{t("Password")}</dt>
        <dd>{guest.password_set ? t("Set") : t("Not set")}</dd>
        <dt className="text-muted-foreground">{t("Last sign-in")}</dt>
        <dd>
          {guest.last_sign_in_at
            ? new Date(guest.last_sign_in_at).toLocaleString()
            : t("Never")}
        </dd>
        {guest.suspended_reason && (
          <>
            <dt className="text-muted-foreground">{t("Reason")}</dt>
            <dd className="break-words">{guest.suspended_reason}</dd>
          </>
        )}
      </dl>
      <GuestApps guestsApi={guestsApi} guest={guest} manage={manage} onSaved={onSaved} />
      <section className="border-b p-3">
        <div className="mb-2 flex items-center justify-between font-medium">
          <h2>{t("Linked records")}</h2>
          {manage && (
            <GuestAction
              label={t("Link record")}
              onClick={() => onOperation("link")}
              disabled={busy}
            >
              <IconLink size={14} />
            </GuestAction>
          )}
        </div>
        <div className="max-h-64 overflow-auto">
          {guest.links.length === 0 && (
            <p className="text-muted-foreground">{t("No linked records")}</p>
          )}
          {guest.links.map((link) => (
            <div
              key={link.id}
              className="flex items-start gap-2 border-t py-2 first:border-0"
            >
              <div className="min-w-0 flex-1">
                <p className="break-words">
                  {link.entity_name ?? t("Restricted record")}
                </p>
                <p className="text-muted-foreground">
                  {link.status === "verified"
                    ? t("Verified")
                    : t("Waiting for verified sign-in")}
                </p>
                <p className="break-words text-muted-foreground">
                  {link.identifier}
                </p>
              </div>
              {manage && (
                <GuestAction
                  label={t("Unlink record")}
                  onClick={() =>
                    void run(() => guestsApi.unlink(guest.id, link.id))
                  }
                  disabled={busy}
                >
                  <IconTrash size={14} />
                </GuestAction>
              )}
            </div>
          ))}
        </div>
      </section>
      <section className="border-b p-3">
        <div className="mb-2 flex items-center justify-between font-medium">
          <h2>{t("Parents and guardians")}</h2>
          {manage && guest.is_minor && (
            <GuestAction
              label={t("Add parent or guardian")}
              onClick={() => onOperation("guardian")}
              disabled={busy}
            >
              <IconUserPlus size={14} />
            </GuestAction>
          )}
        </div>
        <div className="max-h-48 overflow-auto">
          {guest.guardianships.length === 0 && (
            <p className="text-muted-foreground">
              {t("No relationships recorded")}
            </p>
          )}
          {guest.guardianships.map((relation) => (
            <div key={relation.id} className="flex items-center gap-2 py-1">
              <span className="min-w-0 flex-1 break-words">
                {relation.other_name} ·{" "}
                {relation.role === "guardian"
                  ? t("Dependent")
                  : relation.relationship === "parent"
                    ? t("Parent")
                    : relation.relationship === "guardian"
                      ? t("Guardian")
                      : t("Other")}
              </span>
              {manage && relation.role === "minor" && (
                <GuestAction
                  label={t("Remove guardian relationship")}
                  onClick={() =>
                    void run(() =>
                      guestsApi.removeGuardian(guest.id, relation.id),
                    )
                  }
                  disabled={busy}
                >
                  <IconTrash size={14} />
                </GuestAction>
              )}
            </div>
          ))}
        </div>
      </section>
      {guest.is_minor && (
        <section className="p-3">
          <div className="mb-2 flex items-center justify-between font-medium">
            <h2>{t("Consent history")}</h2>
            {manage && (
              <Button
                size="sm"
                variant="outline"
                onClick={() => onOperation("consent")}
                disabled={busy}
              >
                {t("Record consent")}
              </Button>
            )}
          </div>
          <div className="max-h-72 overflow-auto space-y-3">
            {guest.consents.length === 0 && (
              <p className="text-muted-foreground">
                {t(
                  "A parent or guardian must consent before this minor can read app data.",
                )}
              </p>
            )}
            {guest.consents.map((consent) => (
              <div key={consent.id} className="border-t pt-2">
                <p>
                  {new Date(consent.granted_at).toLocaleString()} ·{" "}
                  {consent.granted_by_identity.startsWith("guest:")
                    ? t("Guardian")
                    : t("Staff attestation")}
                </p>
                <p className="whitespace-pre-wrap break-words text-muted-foreground">
                  {consent.statement}
                </p>
                {consent.evidence && (
                  <p className="whitespace-pre-wrap break-words">
                    {consent.evidence}
                  </p>
                )}
                {consent.revoked_at ? (
                  <p>
                    {t("Revoked")} ·{" "}
                    {new Date(consent.revoked_at).toLocaleString()}
                  </p>
                ) : (
                  manage && (
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={busy}
                      onClick={() =>
                        void run(() =>
                          guestsApi.revokeConsent(guest.id, consent.id),
                        )
                      }
                    >
                      {t("Revoke consent")}
                    </Button>
                  )
                )}
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
