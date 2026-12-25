import { useEffect, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useI18n } from "@/lib/i18n";
import {
  type GuestsApi,
  type EntityMatch,
  type GuestApp,
  type GuestDetail,
  type GuestRow,
} from "./adminGuestsApi";

export type GuestOperation =
  "invite" | "edit" | "send" | "suspend" | "link" | "guardian" | "consent";

export function GuestForm({
  guestsApi,
  operation,
  guest,
  onClose,
  onSaved,
}: {
  guestsApi: GuestsApi;
  operation: GuestOperation;
  guest: GuestDetail | null;
  onClose: () => void;
  onSaved: (guest: GuestDetail) => void;
}) {
  const { t } = useI18n();
  const [apps, setApps] = useState<GuestApp[]>([]);
  const [projects, setProjects] = useState<{ id: string; name: string }[]>([]);
  const [project, setProject] = useState("");
  const [search, setSearch] = useState("");
  const [records, setRecords] = useState<EntityMatch[]>([]);
  const [guardians, setGuardians] = useState<GuestRow[]>([]);
  const [choice, setChoice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [ready, setReady] = useState(false);
  const titles: Record<GuestOperation, string> = {
    invite: t("Invite guest"),
    edit: t("Edit guest"),
    send: t("Send sign-in link"),
    suspend: t("Suspend guest"),
    link: t("Link guest to record"),
    guardian: t("Add parent or guardian"),
    consent: t("Record consent"),
  };

  useEffect(() => {
    let active = true;
    const load =
      operation === "send" || operation === "invite"
        ? guestsApi.apps().then((value) => {
            if (active) setApps(value);
          })
        : operation === "link"
          ? guestsApi.projects().then((value) => {
              if (active) {
                setProjects(value);
                setProject(value[0]?.id ?? "");
              }
            })
          : Promise.resolve();
    void load
      .then(() => {
        if (active) setReady(true);
      })
      .catch((cause: unknown) => {
        if (active) setError(String(cause));
      });
    return () => {
      active = false;
    };
  }, [operation, guestsApi]);

  useEffect(() => {
    if (operation !== "link" && operation !== "guardian") return;
    let active = true;
    setChoice("");
    setRecords([]);
    setGuardians([]);
    const timer = setTimeout(() => {
      if (operation === "link" && project && search.trim()) {
        void guestsApi
          .searchRecords(project, search)
          .then((value) => {
            if (active) setRecords(value.items);
          })
          .catch((cause: unknown) => {
            if (active) setError(String(cause));
          });
      } else if (operation === "guardian" && search.trim()) {
        void guestsApi
          .list({ q: search, limit: 20 })
          .then((value) => {
            if (active)
              setGuardians(
                value.items.filter(
                  (item) =>
                    !item.is_minor &&
                    item.id !== guest?.id &&
                    item.status !== "suspended",
                ),
              );
          })
          .catch((cause: unknown) => {
            if (active) setError(String(cause));
          });
      }
    }, 250);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [operation, project, search, guest?.id, guestsApi]);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    const value = (key: string) => String(data.get(key) ?? "");
    setBusy(true);
    setError("");
    try {
      if (operation === "invite") {
        onSaved(
          await guestsApi.invite({
            email: value("email"),
            display_name: value("name"),
            is_minor: data.has("minor"),
            ...(value("app") ? { send_link_app_id: value("app") } : {}),
          }),
        );
      } else if (guest) {
        let updated: GuestDetail;
        switch (operation) {
          case "edit":
            updated = await guestsApi.update(guest.id, {
              display_name: value("name"),
              is_minor: data.has("minor"),
            });
            break;
          case "send":
            await guestsApi.sendLink(guest.id, value("app"));
            updated = await guestsApi.get(guest.id);
            break;
          case "suspend":
            updated = await guestsApi.suspend(
              guest.id,
              value("reason") || null,
            );
            break;
          case "link":
            updated = await guestsApi.link(guest.id, {
              project_id: project,
              entity_id: choice,
              ...(value("identifier")
                ? { identifier: value("identifier") }
                : {}),
              attest: data.has("attest"),
            });
            break;
          case "guardian":
            updated = await guestsApi.addGuardian(guest.id, {
              guardian_guest_id: choice,
              relationship: value("relationship") as
                "parent" | "guardian" | "other",
            });
            break;
          case "consent":
            updated = await guestsApi.recordConsent(
              guest.id,
              value("evidence"),
            );
            break;
        }
        onSaved(updated);
      }
    } catch (cause) {
      setError(String(cause));
    } finally {
      setBusy(false);
    }
  };
  const field = "flex flex-col gap-1 text-xs";
  const select = "h-8 min-w-0 rounded border bg-background px-2 text-sm";
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      <DialogContent className="max-h-[85vh] overflow-auto">
        <DialogHeader>
          <DialogTitle>{titles[operation]}</DialogTitle>
          <DialogDescription>
            {operation === "invite"
              ? t(
                  "Outside people read through published apps with their own access.",
                )
              : guest?.display_name}
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={(event) => void submit(event)}
          className="flex min-w-0 flex-col gap-3"
        >
          {(operation === "invite" || operation === "edit") && (
            <>
              {operation === "invite" && (
                <label className={field}>
                  {t("Email")}
                  <Input
                    name="email"
                    type="email"
                    autoComplete="off"
                    required
                    maxLength={320}
                  />
                </label>
              )}
              <label className={field}>
                {t("Name")}
                <Input
                  name="name"
                  required
                  defaultValue={operation === "edit" ? guest?.display_name : ""}
                  maxLength={200}
                />
              </label>
              <label className="flex items-center gap-2 text-xs">
                <input
                  type="checkbox"
                  name="minor"
                  defaultChecked={operation === "edit" && guest?.is_minor}
                />
                {t("This person is a minor")}
              </label>
            </>
          )}
          {(operation === "invite" || operation === "send") && (
            <label className={field}>
              {t("Email a sign-in link for")}
              <select
                className={select}
                name="app"
                required={operation === "send"}
                defaultValue=""
              >
                <option value="">
                  {operation === "invite"
                    ? t("Do not send yet")
                    : t("Choose an app")}
                </option>
                {apps.map((app) => (
                  <option key={app.id} value={app.id}>
                    {app.name}
                  </option>
                ))}
              </select>
              {ready && apps.length === 0 && (
                <span className="text-muted-foreground">
                  {t(
                    "Publish an app with guest sign-in links to send invitations.",
                  )}
                </span>
              )}
            </label>
          )}
          {operation === "suspend" && (
            <label className={field}>
              {t("Reason")}
              <Input name="reason" maxLength={500} />
              <span className="text-muted-foreground">
                {t("All app data reads are blocked immediately.")}
              </span>
            </label>
          )}
          {operation === "link" && (
            <>
              <label className={field}>
                {t("Project")}
                <select
                  className={select}
                  value={project}
                  onChange={(event) => setProject(event.target.value)}
                  required
                >
                  {projects.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className={field}>
                {t("Find a record")}
                <Input
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                />
              </label>
              <label className={field}>
                {t("Record")}
                <select
                  className={select}
                  value={choice}
                  onChange={(event) => setChoice(event.target.value)}
                  required
                >
                  <option value="">{t("Choose a matching record")}</option>
                  {records.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.canonical_name ?? item.entity_type} ·{" "}
                      {item.entity_type}
                    </option>
                  ))}
                </select>
              </label>
              <label className={field}>
                {t("Verified email on the record")}
                <Input
                  name="identifier"
                  type="email"
                  defaultValue={guest?.email ?? ""}
                />
              </label>
              <label className="flex items-start gap-2 text-xs">
                <input type="checkbox" name="attest" />
                {t(
                  "I verified that this record represents this guest. Grant access without waiting for mailbox verification.",
                )}
              </label>
            </>
          )}
          {operation === "guardian" && (
            <>
              <label className={field}>
                {t("Find an adult guest")}
                <Input
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                />
              </label>
              <label className={field}>
                {t("Parent or guardian")}
                <select
                  className={select}
                  value={choice}
                  onChange={(event) => setChoice(event.target.value)}
                  required
                >
                  <option value="">{t("Choose an adult guest")}</option>
                  {guardians.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.display_name} · {item.email}
                    </option>
                  ))}
                </select>
              </label>
              <label className={field}>
                {t("Relationship")}
                <select name="relationship" className={select}>
                  <option value="parent">{t("Parent")}</option>
                  <option value="guardian">{t("Guardian")}</option>
                  <option value="other">{t("Other")}</option>
                </select>
              </label>
            </>
          )}
          {operation === "consent" && (
            <label className={field}>
              {t("Evidence of consent")}
              <textarea
                name="evidence"
                required
                minLength={1}
                maxLength={2000}
                rows={5}
                className="rounded border bg-background p-2"
              />
              <span className="text-muted-foreground">
                {t(
                  "Record who gave consent, when, and where the signed evidence is held. Your identity and this time are saved with the attestation.",
                )}
              </span>
            </label>
          )}
          {error && (
            <p role="alert" className="text-xs text-destructive">
              {error}
            </p>
          )}
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={onClose}
              disabled={busy}
            >
              {t("Cancel")}
            </Button>
            <Button
              type="submit"
              disabled={
                busy || !ready || (operation === "send" && apps.length === 0)
              }
            >
              {busy
                ? t("Saving")
                : operation === "send"
                  ? t("Send link")
                  : t("Save")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
