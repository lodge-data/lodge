import { IconLoader2 } from "@tabler/icons-react";
import { useEffect, useState, type FormEvent } from "react";
import { apiFetch, hasApiStatus } from "@/api/client";
import { extractErrorMessage } from "@/api/response";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { useAuth } from "@/providers/AuthProvider";
import {
  ORGANIZATION_DELETION_PATH,
  SIGN_IN_AFTER_DELETION,
  type OrganizationDeletion,
} from "./organizationDeletion";
import { DATA_EXPORT_PAGE, showDataExport } from "./dataExport";

/** The organization's own "Delete organization" section, for its administrators. */
export function OrganizationDangerZone() {
  const { t: i18nT } = useI18n();
  const [deletion, setDeletion] = useState<OrganizationDeletion | null>(null);
  const [hidden, setHidden] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [exportFirst, setExportFirst] = useState(false);

  useEffect(() => {
    let current = true;
    apiFetch<OrganizationDeletion>(ORGANIZATION_DELETION_PATH).then(
      (next) => {
        if (current) setDeletion(next);
      },
      (e: unknown) => {
        if (!current) return;
        // Only the organization's own administrators may delete it.
        if (hasApiStatus(e, 403)) setHidden(true);
        else
          setError(
            extractErrorMessage(
              e,
              defineSourceText(
                "Could not check whether this organization can be deleted",
              ),
            ),
          );
      },
    );
    return () => {
      current = false;
    };
  }, []);

  useEffect(() => {
    if (!exportFirst) return;
    // Closing the dialog returns focus to the delete button in a timer the
    // dialog schedules as it unmounts, before this effect runs. This timer
    // therefore runs after it, and the export section keeps the focus.
    const timer = window.setTimeout(() => {
      setExportFirst(false);
      showDataExport();
    }, 0);
    return () => window.clearTimeout(timer);
  }, [exportFirst]);

  if (hidden) return null;
  return (
    <section
      className="space-y-3 rounded border border-destructive/40 p-4"
      aria-labelledby="organization-danger-zone"
    >
      <h2
        id="organization-danger-zone"
        className="text-sm font-semibold text-destructive"
      >
        {i18nT("Delete organization")}
      </h2>
      <p className="text-sm text-muted-foreground">
        {i18nT(
          "Deleting the organization removes all of its data and every member account. It cannot be undone.",
        )}
      </p>
      {error ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
      {deletion?.refusal ? <p className="text-sm">{deletion.refusal}</p> : null}
      <Button
        variant="destructive"
        disabled={!deletion || Boolean(deletion.refusal)}
        onClick={() => setOpen(true)}
      >
        {i18nT("Delete organization")}
      </Button>
      {deletion && !deletion.refusal ? (
        <AlertDialog open={open} onOpenChange={setOpen}>
          {open ? (
            <DeleteOrganizationDialog
              deletion={deletion}
              onExportFirst={() => {
                setOpen(false);
                setExportFirst(true);
              }}
            />
          ) : null}
        </AlertDialog>
      ) : null}
    </section>
  );
}

interface DeleteOrganizationDialogProps {
  deletion: OrganizationDeletion;
  /** Close the dialog and show the "Export your data" section. */
  onExportFirst: () => void;
}

/** Explains what deletion removes and sends it once the name is typed exactly. */
export function DeleteOrganizationDialog({
  deletion,
  onExportFirst,
}: DeleteOrganizationDialogProps) {
  const { t: i18nT } = useI18n();
  const { logout } = useAuth();
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const matched = typed === deletion.name;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!matched || busy) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch<void>(ORGANIZATION_DELETION_PATH, {
        method: "POST",
        body: JSON.stringify({ confirmation: typed }),
      });
    } catch (e: unknown) {
      setError(
        extractErrorMessage(
          e,
          defineSourceText("The organization could not be deleted"),
        ),
      );
      setBusy(false);
      return;
    }
    await logout();
    window.location.assign(SIGN_IN_AFTER_DELETION);
  };

  return (
    <AlertDialogContent>
      <AlertDialogHeader>
        <AlertDialogTitle>
          {i18nT("Delete {name}?", { name: deletion.name })}
        </AlertDialogTitle>
        <AlertDialogDescription>
          {i18nT("This cannot be undone. Deleting the organization:")}
        </AlertDialogDescription>
      </AlertDialogHeader>
      <form className="space-y-4" onSubmit={(event) => void submit(event)}>
        <ul className="list-disc space-y-1 pl-5 text-sm">
          <li>
            {i18nT(
              "Removes every project, table, document, app and file in the organization.",
            )}
          </li>
          <li>
            {i18nT(
              "{count, plural, one {Deletes your account and signs you out.} other {Deletes all # member accounts, yours included, and signs everyone out.}}",
              { count: deletion.member_count },
            )}
          </li>
          <li>
            {i18nT(
              "Cancels the subscription now. Any usage above the plan's allowance that was not billed yet is charged to the card on file.",
            )}
          </li>
        </ul>
        <p className="text-sm text-muted-foreground">
          {i18nT("Keep a copy before you delete it.")}{" "}
          <a
            href={DATA_EXPORT_PAGE}
            onClick={(event) => {
              event.preventDefault();
              onExportFirst();
            }}
            className="font-medium text-primary underline-offset-4 hover:underline"
          >
            {i18nT("Export your data first")}
          </a>
        </p>
        <div className="space-y-2">
          <label
            htmlFor="delete-organization-name"
            className="block text-xs text-muted-foreground"
          >
            {i18nT("Type {name} to confirm.", { name: deletion.name })}
          </label>
          <Input
            id="delete-organization-name"
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
            autoFocus
            autoComplete="off"
            spellCheck={false}
            disabled={busy}
          />
        </div>
        {error ? (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        ) : null}
        <AlertDialogFooter>
          <AlertDialogCancel asChild>
            <Button type="button" variant="outline" disabled={busy}>
              {i18nT("Cancel")}
            </Button>
          </AlertDialogCancel>
          <Button
            type="submit"
            variant="destructive"
            disabled={!matched || busy}
          >
            {busy ? (
              <IconLoader2
                className="mr-1.5 h-4 w-4 animate-spin"
                aria-hidden="true"
              />
            ) : null}
            {i18nT("Delete organization")}
          </Button>
        </AlertDialogFooter>
      </form>
    </AlertDialogContent>
  );
}
