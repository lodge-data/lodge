import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { SearchField } from "@/components/ui/search-field";
import { ErrorNote } from "@/components/ui/section";
import { cn } from "@/lib/utils";
import { IconCheck, IconX } from "@tabler/icons-react";
import { Tabs } from "radix-ui";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useConfirm } from "@/providers/ConfirmProvider";
import { AssetSharingEditor } from "@/modules/members/AssetSharingEditor";
import { sharingPath } from "@/modules/members/assetSharingApi";
import { useI18n } from "@/lib/i18n";
import {
  libraryApi,
  type AccessCheck,
  type AccessVocabularyDimension,
  type FolderAccessInput,
  type ItemAccess,
  type LibraryItem,
} from "./api";
import { confirmedLibraryChange } from "./confirmLibraryChange";
import { LibraryFolderAccessFields } from "./LibraryFolderAccessFields";

type Person = {
  id: string;
  name: string;
  kind: "user" | "guest" | "service_account";
};
const tabClass =
  "min-h-9 border-b-2 border-transparent px-2 text-meta text-muted-foreground hover:text-foreground focus-visible:outline-ring data-[state=active]:border-foreground data-[state=active]:font-medium data-[state=active]:text-foreground";
const panelClass =
  "space-y-4 focus-visible:outline-ring data-[state=inactive]:hidden";

export function LibraryAccessDialog({
  projectId,
  item,
  onClose,
  onSaved,
}: {
  projectId: string;
  item: LibraryItem;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { locale, t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [access, setAccess] = useState<ItemAccess | null>(null);
  const [settings, setSettings] = useState<FolderAccessInput | null>(null);
  const [dimensions, setDimensions] = useState<
    AccessVocabularyDimension[] | null
  >(null);
  const [people, setPeople] = useState<Person[]>([]);
  const [search, setSearch] = useState("");
  const [person, setPerson] = useState("");
  const [check, setCheck] = useState<AccessCheck | null>(null);
  const [canCheck, setCanCheck] = useState(false);
  const [sharing, setSharing] = useState<{ external: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState("overview");
  const [hasChanges, setHasChanges] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    void libraryApi
      .itemAccess(projectId, item.type, item.id)
      .then(async (result) => {
        if (!active) return;
        setAccess(result.access);
        setSettings(result.folder_settings);
        setCanCheck(result.can_check_access);
        setSharing(
          result.can_share ? { external: result.can_share_externally } : null,
        );
        if (result.can_manage_folder) {
          void libraryApi.vocabulary(projectId).then(
            (choices) => {
              if (active) setDimensions(choices.dimensions);
            },
            (cause) => {
              if (active) setError(String(cause));
            },
          );
        }
        if (result.can_check_access) {
          const choices = await libraryApi.principalOptions(projectId);
          if (!active) return;
          setPeople([
            ...choices.users.map((p) => ({ ...p, kind: "user" as const })),
            ...choices.guests.map((p) => ({ ...p, kind: "guest" as const })),
            ...choices.service_accounts.map((p) => ({
              ...p,
              kind: "service_account" as const,
            })),
          ]);
        }
      })
      .catch((cause) => {
        if (active) setError(String(cause));
      });
    return () => {
      active = false;
    };
  }, [projectId, item.type, item.id]);
  const save = async () => {
    if (!settings) return;
    setBusy(true);
    setError("");
    try {
      const changed = await confirmedLibraryChange(
        (token) =>
          libraryApi.setFolderAccess(projectId, item.id, settings, token),
        confirm,
      );
      if (changed) {
        onSaved();
        onClose();
      }
    } catch (cause) {
      setError(String(cause));
    } finally {
      setBusy(false);
    }
  };
  const runCheck = async (value: string) => {
    const selected = people.find((p) => `${p.kind}:${p.id}` === value);
    if (!selected) return;
    setBusy(true);
    setError("");
    try {
      setCheck(
        await libraryApi.checkAccess(
          projectId,
          item.type,
          item.id,
          selected.id,
          selected.kind,
        ),
      );
    } catch (cause) {
      setError(String(cause));
    } finally {
      setBusy(false);
    }
  };
  const names = new Map(
    dimensions?.flatMap((dimension) =>
      dimension.keys.map((key) => [key.id, key.name] as const),
    ),
  );
  const keyName = (key: { id: string; name: string }) =>
    names.get(key.id) ?? key.name;
  const alternatives = new Intl.ListFormat(locale, { type: "disjunction" });
  const requirements = (rule: Pick<ItemAccess, "scopes" | "markings">) => (
    <ul className="max-h-36 space-y-1 overflow-y-auto break-words">
      {rule.scopes.map((scope) => (
        <li key={scope.dimension_id}>
          {alternatives.format(scope.keys.map(keyName))}
        </li>
      ))}
      {rule.markings.map((key) => (
        <li key={key.id}>
          {i18nT("Clearance for {name}", { name: keyName(key) })}
        </li>
      ))}
    </ul>
  );
  const visiblePeople = people.filter((p) =>
    p.name.toLocaleLowerCase().includes(search.toLocaleLowerCase()),
  );
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      <DialogContent className="flex h-[min(85dvh,38rem)] flex-col gap-0 overflow-hidden p-0 sm:max-w-lg">
        <DialogHeader className="shrink-0 px-5 pt-5 pb-3 pr-10 text-left">
          <DialogTitle className="text-[22px] font-normal leading-7">
            {i18nT("Share {name}", { name: item.name })}
          </DialogTitle>
          <DialogDescription className="sr-only">
            {i18nT("Who can see this item")}
          </DialogDescription>
        </DialogHeader>
        {!access ? (
          <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-4">
            {!error && (
              <div role="status" className="space-y-3">
                <Skeleton className="h-4 w-32" />
                <Skeleton className="h-12 w-full" />
                <span className="sr-only">{i18nT("Loading access")}</span>
              </div>
            )}
          </div>
        ) : (
          <Tabs.Root
            value={tab}
            onValueChange={setTab}
            className="flex min-h-0 flex-1 flex-col text-meta"
          >
            {(settings || canCheck) && (
              <Tabs.List
                aria-label={i18nT("Access")}
                className="flex shrink-0 flex-wrap gap-x-2 border-b px-3"
              >
                <Tabs.Trigger value="overview" className={tabClass}>
                  {i18nT("Overview")}
                </Tabs.Trigger>
                {settings && (
                  <Tabs.Trigger value="settings" className={tabClass}>
                    {i18nT("Folder settings")}
                  </Tabs.Trigger>
                )}
                {canCheck && (
                  <Tabs.Trigger value="check" className={tabClass}>
                    {i18nT("Check access")}
                  </Tabs.Trigger>
                )}
              </Tabs.List>
            )}
            <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
              <Tabs.Content value="overview" forceMount className={panelClass}>
                {sharing ? (
                  <AssetSharingEditor
                    base={sharingPath(projectId, item.type, item.id)}
                    external={sharing.external}
                    onSaved={onSaved}
                  />
                ) : (
                  <section className="space-y-1">
                    <h3 className="text-sm font-medium">
                      {i18nT("Who can open this")}
                    </h3>
                    <p className="text-muted-foreground">
                      {access.open
                        ? i18nT("Everyone in this project")
                        : i18nT("Restricted")}
                    </p>
                    {!access.open && requirements(access)}
                  </section>
                )}
                {access.sources.length > 0 && (
                  <section className="space-y-1.5">
                    <h3 className="text-sm font-medium">
                      {i18nT("Where access comes from")}
                    </h3>
                    <ul className="max-h-44 divide-y overflow-y-auto rounded-md border">
                      {access.sources.map((source, index) => (
                        <li
                          key={`${source.kind}:${source.folder_id ?? source.source_id ?? index}`}
                          className="space-y-0.5 px-3 py-2 text-muted-foreground"
                        >
                          <p className="break-words font-medium text-foreground">
                            {source.folder_id === item.id &&
                            item.type === "folder"
                              ? i18nT("Set on this folder")
                              : source.label}
                          </p>
                          {requirements(source)}
                        </li>
                      ))}
                    </ul>
                  </section>
                )}
              </Tabs.Content>
              {settings && (
                <Tabs.Content value="settings" className={panelClass}>
                  {dimensions ? (
                    <LibraryFolderAccessFields
                      dimensions={dimensions}
                      settings={settings}
                      disabled={busy}
                      onChange={(next) => {
                        setSettings(next);
                        setHasChanges(true);
                      }}
                    />
                  ) : (
                    !error && (
                      <Skeleton
                        className="h-16 w-full"
                        aria-label={i18nT("Loading access")}
                      />
                    )
                  )}
                </Tabs.Content>
              )}
              {canCheck && (
                <Tabs.Content value="check" className={panelClass}>
                  <div className="flex gap-2">
                    <SearchField
                      className="flex-1"
                      label={i18nT("Find a person")}
                      placeholder={i18nT("Find a person")}
                      value={search}
                      onValueChange={(value) => {
                        setSearch(value);
                        setPerson("");
                        setCheck(null);
                      }}
                    />
                  </div>
                  {(search || person) && (
                    <ul
                      aria-label={i18nT("Person to check")}
                      className="max-h-44 divide-y overflow-y-auto rounded-lg border"
                    >
                      {visiblePeople.length === 0 && (
                        <li className="px-3 py-3 text-center text-xs text-muted-foreground">
                          {i18nT("No one matches.")}
                        </li>
                      )}
                      {visiblePeople.map((p) => {
                        const value = `${p.kind}:${p.id}`;
                        return (
                          <li key={value}>
                            <button
                              type="button"
                              aria-pressed={person === value}
                              disabled={busy}
                              onClick={() => {
                                setPerson(value);
                                setCheck(null);
                                void runCheck(value);
                              }}
                              className={cn(
                                "flex w-full items-center gap-3 px-3 py-2 text-left hover:bg-surface-hover focus-visible:bg-muted/60 focus-visible:outline-none",
                                person === value && "bg-surface-selected",
                              )}
                            >
                              <span className="flex size-7 shrink-0 items-center justify-center rounded-full bg-muted text-caption font-medium uppercase text-muted-foreground">
                                {p.name.slice(0, 1)}
                              </span>
                              <span className="min-w-0 flex-1 truncate">
                                {p.name}
                              </span>
                              {p.kind !== "user" && (
                                <span className="shrink-0 text-caption text-muted-foreground">
                                  {p.kind === "guest"
                                    ? i18nT("Guest")
                                    : i18nT("Service account")}
                                </span>
                              )}
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  )}
                  {check && (
                    <div
                      role="status"
                      className={cn(
                        "flex items-start gap-2.5 rounded-lg border px-3 py-2.5 text-xs leading-5",
                        check.allowed
                          ? "border-emerald-500/30 bg-emerald-500/8"
                          : "border-destructive/30 bg-destructive/5",
                      )}
                    >
                      {check.allowed ? (
                        <IconCheck
                          size={16}
                          className="mt-0.5 shrink-0 text-emerald-600"
                        />
                      ) : (
                        <IconX
                          size={16}
                          className="mt-0.5 shrink-0 text-destructive"
                        />
                      )}
                      <div className="min-w-0">
                        <p className="text-meta font-medium">
                          {check.allowed
                            ? i18nT("They can see this")
                            : i18nT("They cannot see this yet")}
                        </p>
                        {!check.allowed && (
                          <div className="text-muted-foreground">
                            <p>{i18nT("They would need:")}</p>
                            {requirements({
                              scopes: check.missing_scopes,
                              markings: check.missing_markings,
                            })}
                          </div>
                        )}
                      </div>
                    </div>
                  )}
                </Tabs.Content>
              )}
            </div>
          </Tabs.Root>
        )}
        {error && (
          <div className="mx-5 mt-2 max-h-24 shrink-0 overflow-y-auto">
            <ErrorNote>{error}</ErrorNote>
          </div>
        )}
        <DialogFooter className="shrink-0 border-t px-5 py-3">
          {settings && (tab === "settings" || hasChanges) ? (
            <>
              <Button variant="ghost" disabled={busy} onClick={onClose}>
                {i18nT("Cancel")}
              </Button>
              <Button
                className="rounded-full px-5"
                disabled={busy || !hasChanges}
                onClick={() => void save()}
              >
                {busy ? i18nT("Saving") : i18nT("Save folder access")}
              </Button>
            </>
          ) : (
            <Button
              className="rounded-full px-5"
              disabled={busy}
              onClick={onClose}
            >
              {i18nT("Done")}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
