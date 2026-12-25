import { useEffect, useState, type FormEvent } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { nativeSelectCls } from "@/modules/custom-fields/styles";
import { extractErrorMessage } from "@/api/response";
import { useI18n } from "@/lib/i18n";
import type {
  EntityMatch,
  GuestApp,
  GuestRow,
  GuestsApi,
} from "@/modules/admin/adminGuestsApi";

function useProjectRecordSearch(
  guestsApi: GuestsApi,
  projectId: string,
  search: string,
  enabled: boolean,
) {
  const [matches, setMatches] = useState<EntityMatch[]>([]);
  useEffect(() => {
    if (!enabled || !search.trim()) {
      setMatches([]);
      return;
    }
    let active = true;
    const timer = window.setTimeout(() => {
      void guestsApi
        .searchRecords(projectId, search.trim())
        .then((res) => {
          if (active) setMatches(res.items);
        })
        .catch(() => {
          if (active) setMatches([]);
        });
    }, 180);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [enabled, guestsApi, projectId, search]);
  return matches;
}

export function InviteProjectGuestDialog({
  projectId,
  guestsApi,
  projectApps,
  onClose,
  onInvited,
}: {
  projectId: string;
  guestsApi: GuestsApi;
  projectApps: GuestApp[];
  onClose: () => void;
  onInvited: (linkedToProject: boolean) => void;
}) {
  const { t: i18nT } = useI18n();
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [isMinor, setIsMinor] = useState(false);
  const [appId, setAppId] = useState(projectApps.length === 1 ? projectApps[0].id : "");
  const [recordQuery, setRecordQuery] = useState("");
  const [pickedRecord, setPickedRecord] = useState<EntityMatch | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const matches = useProjectRecordSearch(
    guestsApi,
    projectId,
    recordQuery,
    !pickedRecord,
  );

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!email.trim() || busy) return;
    setBusy(true);
    setError("");
    try {
      const invited = await guestsApi.invite({
        email: email.trim(),
        display_name: displayName.trim(),
        is_minor: isMinor,
        send_link_app_id: appId || undefined,
      });
      if (pickedRecord) {
        await guestsApi.link(invited.id, {
          project_id: projectId,
          entity_id: pickedRecord.id,
          attest: true,
        });
      }
      toast.success(
        i18nT("Invited guest {value0}", { value0: invited.display_name || email.trim() }),
      );
      onInvited(Boolean(pickedRecord));
      onClose();
    } catch (cause) {
      setError(extractErrorMessage(cause, i18nT("Could not invite guest")));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{i18nT("Invite guest")}</DialogTitle>
          <DialogDescription>
            {i18nT(
              "Guests sign in through published apps only and never receive a workspace seat.",
            )}
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={(event) => void submit(event)} className="grid gap-3">
          <label className="grid gap-1 text-xs">
            <span className="font-medium">{i18nT("Email")}</span>
            <Input
              type="email"
              required
              autoFocus
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              placeholder="guest@example.com"
            />
          </label>
          <label className="grid gap-1 text-xs">
            <span className="font-medium">{i18nT("Display name")}</span>
            <Input
              value={displayName}
              onChange={(event) => setDisplayName(event.target.value)}
              placeholder={i18nT("Optional")}
            />
          </label>
          <div className="grid gap-1 text-xs">
            <span className="font-medium">
              {i18nT("Link to a record in this project (optional)")}
            </span>
            {pickedRecord ? (
              <div className="flex items-center justify-between gap-2 rounded-md border selection-glass px-2.5 py-1.5 text-xs">
                <span className="min-w-0 truncate">
                  {pickedRecord.canonical_name ?? pickedRecord.id}{" "}
                  <span className="text-muted-foreground">
                    ({pickedRecord.entity_type})
                  </span>
                </span>
                <Button
                  type="button"
                  size="xs"
                  variant="ghost"
                  onClick={() => {
                    setPickedRecord(null);
                    setRecordQuery("");
                  }}
                >
                  {i18nT("Change")}
                </Button>
              </div>
            ) : (
              <>
                <Input
                  value={recordQuery}
                  onChange={(event) => setRecordQuery(event.target.value)}
                  placeholder={i18nT("Search records by name…")}
                />
                {matches.length > 0 && (
                  <ul className="max-h-36 divide-y divide-border/60 overflow-y-auto rounded-md border border-border bg-card">
                    {matches.map((match) => (
                      <li key={match.id}>
                        <button
                          type="button"
                          onClick={() => setPickedRecord(match)}
                          className="flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left text-xs hover:bg-surface-hover"
                        >
                          <span className="truncate font-medium">
                            {match.canonical_name ?? match.id}
                          </span>
                          <span className="shrink-0 text-caption text-muted-foreground">
                            {match.entity_type}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </>
            )}
          </div>
          {projectApps.length > 0 && (
            <label className="grid gap-1 text-xs">
              <span className="font-medium">
                {i18nT("Email first sign-in link for app")}
              </span>
              <select
                className={nativeSelectCls}
                value={appId}
                onChange={(event) => setAppId(event.target.value)}
              >
                <option value="">{i18nT("Do not send a link yet")}</option>
                {projectApps.map((app) => (
                  <option key={app.id} value={app.id}>
                    {app.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label className="flex items-center gap-2 text-xs text-muted-foreground">
            <input
              type="checkbox"
              checked={isMinor}
              onChange={(event) => setIsMinor(event.target.checked)}
            />
            <span>{i18nT("Minor (requires parent or guardian consent)")}</span>
          </label>
          {error && (
            <p role="alert" className="text-xs text-destructive">
              {error}
            </p>
          )}
          <DialogFooter>
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={onClose}
              className="rounded-md"
            >
              {i18nT("Cancel")}
            </Button>
            <Button
              type="submit"
              size="sm"
              disabled={busy || !email.trim()}
              className="rounded-md"
            >
              {busy ? i18nT("Inviting…") : i18nT("Invite guest")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function LinkProjectGuestDialog({
  projectId,
  guest,
  guestsApi,
  onClose,
  onLinked,
}: {
  projectId: string;
  guest: GuestRow;
  guestsApi: GuestsApi;
  onClose: () => void;
  onLinked: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [search, setSearch] = useState("");
  const [picked, setPicked] = useState<EntityMatch | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const matches = useProjectRecordSearch(guestsApi, projectId, search, !picked);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!picked || busy) return;
    setBusy(true);
    setError("");
    try {
      await guestsApi.link(guest.id, {
        project_id: projectId,
        entity_id: picked.id,
        attest: true,
      });
      toast.success(
        i18nT("Linked {value0} to {value1}", {
          value0: guest.display_name || guest.email || guest.id,
          value1: picked.canonical_name ?? picked.id,
        }),
      );
      onLinked();
      onClose();
    } catch (cause) {
      setError(extractErrorMessage(cause, i18nT("Could not link record")));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>
            {i18nT("Link {value0} to a record", {
              value0: guest.display_name || guest.email || guest.id,
            })}
          </DialogTitle>
          <DialogDescription>
            {i18nT(
              "Access rules use this link to determine which project records this guest can see in published apps.",
            )}
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={(event) => void submit(event)} className="grid gap-3">
          {picked ? (
            <div className="flex items-center justify-between gap-2 rounded-md border selection-glass px-2.5 py-2 text-xs">
              <span className="min-w-0 truncate font-medium">
                {picked.canonical_name ?? picked.id}{" "}
                <span className="font-normal text-muted-foreground">
                  ({picked.entity_type})
                </span>
              </span>
              <Button
                type="button"
                size="xs"
                variant="ghost"
                onClick={() => {
                  setPicked(null);
                  setSearch("");
                }}
              >
                {i18nT("Change")}
              </Button>
            </div>
          ) : (
            <div className="grid gap-1.5">
              <Input
                autoFocus
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder={i18nT("Search records in this project…")}
              />
              {matches.length > 0 && (
                <ul className="max-h-48 divide-y divide-border/60 overflow-y-auto rounded-md border border-border bg-card">
                  {matches.map((match) => (
                    <li key={match.id}>
                      <button
                        type="button"
                        onClick={() => setPicked(match)}
                        className="flex w-full items-center justify-between gap-2 px-2.5 py-2 text-left text-xs hover:bg-surface-hover"
                      >
                        <span className="truncate font-medium">
                          {match.canonical_name ?? match.id}
                        </span>
                        <span className="shrink-0 text-caption text-muted-foreground">
                          {match.entity_type}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {error && (
            <p role="alert" className="text-xs text-destructive">
              {error}
            </p>
          )}
          <DialogFooter>
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={onClose}
              className="rounded-md"
            >
              {i18nT("Cancel")}
            </Button>
            <Button
              type="submit"
              size="sm"
              disabled={busy || !picked}
              className="rounded-md"
            >
              {busy ? i18nT("Linking…") : i18nT("Link record")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
