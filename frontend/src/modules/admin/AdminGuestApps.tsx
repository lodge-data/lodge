/**
 * The apps a guest may open, on their page under Admin, Guests.
 *
 * A guest signs in only to the apps listed here, and their Apps page lists
 * exactly these. Inviting a guest to an app adds it; this section adds others,
 * with or without an emailed sign-in link, and takes one away, which ends the
 * guest's sessions on it at once. An app that is unpublished or no longer
 * signs guests in stays listed, marked, and opens again when it does.
 */

import { IconLoader2, IconTrash } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Field, fieldClass } from "@/components/ui/field";
import { useI18n } from "@/lib/i18n";
import { useConfirm } from "@/providers/ConfirmProvider";
import type { GuestApp, GuestDetail, GuestsApi } from "./adminGuestsApi";
import { GuestAction } from "./AdminGuestInspector";

export function GuestApps({
  guestsApi,
  guest,
  manage,
  onSaved,
}: {
  guestsApi: GuestsApi;
  guest: GuestDetail;
  manage: boolean;
  onSaved: (guest: GuestDetail) => void;
}) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [choices, setChoices] = useState<GuestApp[] | null>(null);
  const [choice, setChoice] = useState("");
  const [sendLink, setSendLink] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!manage) return;
    let active = true;
    guestsApi
      .apps()
      .then((apps) => {
        if (active) setChoices(apps);
      })
      .catch((cause) => {
        if (active) setError(String(cause));
      });
    return () => {
      active = false;
    };
  }, [guestsApi, manage]);

  const run = async (action: () => Promise<GuestDetail>) => {
    setBusy(true);
    setError("");
    try {
      onSaved(await action());
      setChoice("");
    } catch (cause) {
      setError(String(cause));
    } finally {
      setBusy(false);
    }
  };

  const removeApp = async (appId: string, name: string) => {
    if (
      await confirm({
        title: i18nT("Take {app} away?", { app: name }),
        description: i18nT(
          "They can no longer sign in to it, and any session they have open on it ends now.",
        ),
        confirmLabel: i18nT("Take away"),
        variant: "destructive",
      })
    )
      void run(() => guestsApi.removeApp(guest.id, appId));
  };

  const granted = new Set(guest.apps.map((app) => app.id));
  const addable = (choices ?? []).filter((app) => !granted.has(app.id));

  return (
    <section className="border-b p-3">
      <h2 className="mb-2 font-medium">{i18nT("Apps")}</h2>
      <p className="mb-2 text-muted-foreground">
        {i18nT("They can sign in only to these apps, and see them on their Apps page.")}
      </p>
      {error && (
        <p role="alert" className="mb-2 break-words text-destructive">
          {error}
        </p>
      )}
      {guest.apps.length === 0 ? (
        <p className="text-muted-foreground">{i18nT("No apps yet")}</p>
      ) : (
        <ul className="mb-2">
          {guest.apps.map((app) => (
            <li key={app.id} className="flex items-start gap-2 border-t py-2 first:border-0">
              <div className="min-w-0 flex-1">
                <p className="break-words">{app.name}</p>
                {app.available ? null : (
                  <p className="text-muted-foreground">
                    {i18nT("Not open to guests right now")}
                  </p>
                )}
              </div>
              {manage && (
                <GuestAction
                  label={i18nT("Take {app} away", { app: app.name })}
                  onClick={() => void removeApp(app.id, app.name)}
                  disabled={busy}
                >
                  <IconTrash size={14} />
                </GuestAction>
              )}
            </li>
          ))}
        </ul>
      )}
      {manage && choices !== null && addable.length > 0 && (
        <div className="flex flex-col gap-2 border-t pt-2">
          <Field label={i18nT("Add an app")}>
            <select
              className={fieldClass}
              value={choice}
              onChange={(event) => setChoice(event.target.value)}
              disabled={busy}
            >
              <option value="">{i18nT("Choose an app")}</option>
              {addable.map((app) => (
                <option key={app.id} value={app.id}>
                  {app.name}
                </option>
              ))}
            </select>
          </Field>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={sendLink}
              onChange={(event) => setSendLink(event.target.checked)}
              disabled={busy || guest.status === "suspended"}
            />
            {i18nT("Email them a sign-in link")}
          </label>
          <Button
            size="sm"
            variant="outline"
            className="self-start"
            disabled={busy || !choice}
            onClick={() =>
              void run(() =>
                guestsApi.grantApp(
                  guest.id,
                  choice,
                  sendLink && guest.status !== "suspended",
                ),
              )
            }
          >
            {busy && <IconLoader2 size={14} className="animate-spin" />}
            {i18nT("Add app")}
          </Button>
        </div>
      )}
    </section>
  );
}
