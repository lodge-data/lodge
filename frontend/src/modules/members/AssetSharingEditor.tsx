import { IconTrash } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import { useAuth } from "@/providers/AuthProvider";
import {
  namedRecipients,
  readSharing,
  recipientKey,
  saveSharing,
  type AssetSharing,
  type GeneralAccess,
  type Recipient,
  type RecipientRole,
} from "./assetSharingApi";
import { SharingProgress } from "./SharingProgress";
import { SharingRecipientPicker } from "./SharingRecipientPicker";

const audience = (value: AssetSharing | null) =>
  value &&
  JSON.stringify({
    access: value.general_access,
    recipients: namedRecipients(value)
      .map((recipient) => `${recipientKey(recipient)}:${recipient.role}`)
      .sort(),
  });

/** The role a newly named recipient starts with under each access choice. */
const defaultRole = (access: GeneralAccess): RecipientRole =>
  access === "restricted" ? "viewer" : "editor";

export function AssetSharingEditor({
  base,
  onSaved,
  external = true,
}: {
  base: string;
  onSaved?: () => void;
  /** Only sharing administrators may name guests and service accounts. */
  external?: boolean;
}) {
  const { t } = useI18n();
  const { user } = useAuth();
  const [value, setValue] = useState<AssetSharing | null>(null);
  const [saved, setSaved] = useState<AssetSharing | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [acknowledged, setAcknowledged] = useState(false);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    let live = true;
    setValue(null);
    setSaved(null);
    setError("");
    setAcknowledged(false);
    void readSharing(base)
      .then((next) => {
        if (live) {
          setValue(next);
          setSaved(next);
        }
      })
      .catch((cause) => {
        if (live)
          setError(
            cause instanceof Error
              ? cause.message
              : t("Unable to load sharing"),
          );
      });
    return () => {
      live = false;
    };
  }, [base, refresh, t]);
  const mine = (recipient: Recipient) =>
    recipient.principal_kind === "user" &&
    recipient.principal_id === user?.user_id;
  const kept = value ? namedRecipients(value) : [];
  // Restricting either audience can remove the person saving it from that
  // audience. They confirm it unless they keep editor access themselves.
  const own = kept.some(
    (recipient) => mine(recipient) && recipient.role === "editor",
  );
  const narrowing = value !== null && value.general_access !== "project_edit";
  const dirty = audience(value) !== audience(saved);
  const names = {
    user: t("Person"),
    group: t("Group"),
    role: t("Role"),
    guest: t("Guest"),
    service_account: t("Service account"),
  };
  const save = async () => {
    if (!value) return;
    setBusy(true);
    setError("");
    try {
      const next = await saveSharing(base, value);
      setValue(next);
      setSaved(next);
      onSaved?.();
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : t("Unable to save sharing"),
      );
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="min-w-0 space-y-3">
      {error && (
        <div
          role="alert"
          className="flex items-center gap-2 text-xs text-destructive"
        >
          <span className="min-w-0 flex-1">{error}</span>
          <Button
            size="xs"
            variant="outline"
            onClick={() => setRefresh((count) => count + 1)}
          >
            {t("Reload")}
          </Button>
        </div>
      )}
      {!value ? (
        <p className="text-xs text-muted-foreground">{t("Loading sharing…")}</p>
      ) : (
        <>
          <label className="block space-y-1 text-sm font-medium">
            <span>{t("General access")}</span>
            <select
              aria-label={t("General access")}
              value={value.general_access}
              disabled={busy}
              className="h-9 w-full rounded border bg-background px-3 text-sm font-normal"
              onChange={(event) => {
                const access = event.target.value as GeneralAccess;
                setAcknowledged(false);
                const current = namedRecipients({
                  ...value,
                  general_access: access,
                });
                setValue({
                  ...value,
                  general_access: access,
                  recipients:
                    access !== "project_edit" && !current.some(mine) && user
                      ? [
                          ...value.recipients.filter(
                            (recipient) => !mine(recipient),
                          ),
                          {
                            principal_kind: "user",
                            principal_id: user.user_id,
                            label: user.display_name || user.email,
                            role: "editor",
                          },
                        ]
                      : value.recipients,
                });
              }}
            >
              <option value="restricted">
                {t("Restricted: only people added below")}
              </option>
              <option value="project_view">
                {t(
                  "Everyone in this project can view; people added below can edit",
                )}
              </option>
              <option value="project_edit">
                {t("Everyone in this project can view and edit")}
              </option>
            </select>
          </label>
          <p className="text-xs text-muted-foreground">
            {t(
              "Editing also needs a project role that allows edits. Folder restrictions and security rules still apply.",
            )}
          </p>
          {narrowing && (
            <>
              <SharingRecipientPicker
                base={base}
                recipients={kept}
                external={external}
                disabled={busy || kept.length >= 500}
                onPick={(recipient) => {
                  setAcknowledged(false);
                  const role = defaultRole(value.general_access);
                  if (
                    !kept.some(
                      (current) =>
                        recipientKey(current) === recipientKey(recipient),
                    )
                  )
                    setValue({
                      ...value,
                      // A viewer kept from a restricted share returns as an editor.
                      recipients: [
                        ...value.recipients.filter(
                          (current) =>
                            recipientKey(current) !== recipientKey(recipient),
                        ),
                        { ...recipient, role },
                      ],
                    });
                }}
              />
              <div
                className="max-h-52 divide-y overflow-y-auto"
                aria-label={t("People and groups with access")}
              >
                {kept.map((recipient) => (
                  <div
                    key={recipientKey(recipient)}
                    className="flex min-h-10 items-center gap-2 py-1"
                  >
                    <span className="min-w-0 flex-1 truncate text-sm">
                      {recipient.label}
                      {mine(recipient) ? (
                        <span className="ml-1 text-xs text-muted-foreground">
                          {t("(you)")}
                        </span>
                      ) : null}
                    </span>
                    <span className="text-xs text-muted-foreground">
                      {names[recipient.principal_kind]}
                    </span>
                    {value.general_access === "restricted" ? (
                      <select
                        aria-label={t("Access for {name}", {
                          name: recipient.label,
                        })}
                        value={recipient.role ?? "viewer"}
                        disabled={busy}
                        className="h-7 rounded border bg-background px-2 text-xs"
                        onChange={(event) => {
                          setAcknowledged(false);
                          const role = event.target.value as RecipientRole;
                          setValue({
                            ...value,
                            recipients: value.recipients.map((current) =>
                              recipientKey(current) === recipientKey(recipient)
                                ? { ...current, role }
                                : current,
                            ),
                          });
                        }}
                      >
                        <option value="viewer">{t("Viewer")}</option>
                        <option value="editor">{t("Editor")}</option>
                      </select>
                    ) : (
                      <span className="text-xs text-muted-foreground">
                        {t("Editor")}
                      </span>
                    )}
                    <ShellTooltip
                      label={t("Remove {name}", { name: recipient.label })}
                    >
                      <Button
                        size="icon-xs"
                        variant="ghost"
                        aria-label={t("Remove {name}", {
                          name: recipient.label,
                        })}
                        disabled={busy}
                        onClick={() => {
                          setAcknowledged(false);
                          setValue({
                            ...value,
                            recipients: value.recipients.filter(
                              (current) =>
                                recipientKey(current) !==
                                recipientKey(recipient),
                            ),
                          });
                        }}
                      >
                        <IconTrash />
                      </Button>
                    </ShellTooltip>
                  </div>
                ))}
                {!kept.length && (
                  <p className="py-3 text-xs text-muted-foreground">
                    {value.general_access === "restricted"
                      ? t(
                          "No one has been added. Saving may remove your access.",
                        )
                      : t(
                          "No one has been added. Saving stops everyone from editing this item.",
                        )}
                  </p>
                )}
              </div>
              {!own && (
                <label className="flex items-start gap-2 text-xs">
                  <input
                    type="checkbox"
                    checked={acknowledged}
                    onChange={(event) => setAcknowledged(event.target.checked)}
                  />
                  {t(
                    "I understand this may remove my access or my ability to edit.",
                  )}
                </label>
              )}
            </>
          )}
          {value.latest_job_id && (
            <SharingProgress
              key={value.latest_job_id}
              base={base}
              jobId={value.latest_job_id}
            />
          )}
          <div className="flex justify-end">
            <Button
              size="sm"
              disabled={busy || !dirty || (narrowing && !own && !acknowledged)}
              onClick={() => void save()}
            >
              {busy ? t("Saving…") : t("Save")}
            </Button>
          </div>
        </>
      )}
    </div>
  );
}
