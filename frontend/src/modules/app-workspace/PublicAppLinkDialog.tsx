import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import {
  IconCheck,
  IconCopy,
  IconExternalLink,
  IconLock,
  IconRefresh,
  IconWorldOff,
} from "@tabler/icons-react";
import { toast } from "sonner";
import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Pill } from "@/components/ui/pill";
import { ErrorNote } from "@/components/ui/section";
import { TabStrip, type TabItem } from "@/components/ui/tab-strip";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { AppDataLink } from "./AppDataLink";
import {
  publicAppLink,
  type PublicAppPublication,
  type PublicAppPublicationState,
} from "./appPublication";
import { providerPreset, type AccessRead } from "./publicAppAccess";
import { PublishedAppEvidenceDocuments } from "./PublicAppEvidenceDocuments";
import { PublishedAppSources } from "./PublicAppSources";
import { PublishedAppAddress } from "./PublishedAppAddress";
import { PublishedAppBadgeSetting } from "./PublishedAppBadgeSetting";
import { PublishedAppLook } from "./PublishedAppLook";
import type { PublishedAppLook as Look } from "./usePublishedAppLook";

type DialogTab = "overview" | "appearance" | "sources" | "evidence";

/**
 * Dialog for managing a live published app: shareable link & access overview,
 * appearance/branding, cross-project sources, and released evidence documents.
 */
export function PublicAppLinkDialog({
  open,
  onOpenChange,
  workspaceId,
  projectId,
  appName,
  currentRevision,
  colorScheme,
  publication,
  canManageCustomDomains,
  access,
  look,
  writeback,
  hasWritebackWarnings,
  busy,
  error,
  onChangeAccess,
  onRepublish,
  onRevoke,
  onUpdatePublication,
  onRenamed,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workspaceId: string;
  projectId: string;
  appName: string;
  currentRevision: number;
  colorScheme: "light" | "dark";
  publication: PublicAppPublication;
  canManageCustomDomains?: boolean;
  access: AccessRead | null;
  look: Look;
  writeback: ReactNode;
  hasWritebackWarnings: boolean;
  busy: boolean;
  error: string | null;
  onChangeAccess: () => void;
  onRepublish: () => void;
  onRevoke: () => void;
  onUpdatePublication: (next: PublicAppPublicationState) => void;
  onRenamed?: () => void;
}) {
  const { t: i18nT, formatDateTime } = useI18n();
  const tabIdPrefix = useId();
  const [tab, setTab] = useState<DialogTab>("overview");
  const [visited, setVisited] = useState<Set<DialogTab>>(
    () => new Set<DialogTab>(["overview"]),
  );
  const [copied, setCopied] = useState(false);
  const copyTimer = useRef<number | null>(null);

  useEffect(() => {
    if (!open) {
      setTab("overview");
      setVisited(new Set<DialogTab>(["overview"]));
      setCopied(false);
    }
  }, [open]);

  useEffect(() => {
    return () => {
      if (copyTimer.current !== null) window.clearTimeout(copyTimer.current);
    };
  }, []);

  const selectTab = (next: DialogTab) => {
    setTab(next);
    setVisited((current) =>
      current.has(next) ? current : new Set(current).add(next),
    );
  };

  const fallbackLink = publication.token
    ? publicAppLink(publication.token)
    : null;
  const link = publication.subdomain_url ?? fallbackLink;
  const hasUnpublishedChanges = publication.revision !== currentRevision;
  const guestLink = access?.mode === "guest_link";
  const organization = access?.mode === "organization";
  const signedIn = access?.mode === "signed_in" || guestLink || organization;
  // "Your own backend" names the preset, not the accounts: say "your app's accounts".
  const provider =
    access?.sign_in?.provider === "custom"
      ? undefined
      : providerPreset(access?.sign_in?.provider);

  const accessBadge = organization
    ? i18nT("Organization")
    : guestLink
      ? i18nT("Invited guests")
      : signedIn
        ? i18nT("Signed-in users")
        : i18nT("Anyone with link");

  const accessDescription = organization
    ? i18nT(
        "People in your organization can open {value0} from this link by signing in to Lodge. Each sees only what their access allows.",
        { value0: appName },
      )
    : guestLink
      ? i18nT(
          "Guests you invite can open {value0} from this link by signing in with an emailed link.",
          { value0: appName },
        )
      : signedIn
        ? i18nT(
            "Users signed in with {value1} can open {value0} from this link.",
            {
              value0: appName,
              value1: provider
                ? i18nT(provider.label)
                : i18nT("your app's accounts"),
            },
          )
        : i18nT(
            "Anyone with this link can open {value0} without signing in.",
            { value0: appName },
          );

  const sourceCount = publication.sources.length;
  const hasRevokedSource = publication.sources.some(
    (source) => source.status === "revoked",
  );
  const hasPendingSource = publication.sources.some(
    (source) => source.status === "pending",
  );

  const evidenceCount = publication.evidence_documents.length;
  const hasBlockedEvidence = publication.evidence_documents.some(
    (doc) => !doc.released,
  );

  const tabs: TabItem<DialogTab>[] = [
    { id: "overview", label: i18nT("Overview") },
    {
      id: "appearance",
      label: (
        <span className="inline-flex items-center gap-1.5">
          {i18nT("Appearance")}
          {look.changed ? <Pill tone="warn">{i18nT("Pending")}</Pill> : null}
        </span>
      ),
    },
    {
      id: "sources",
      label: (
        <span className="inline-flex items-center gap-1.5">
          {i18nT("Sources")}
          {sourceCount > 0 ? (
            <Pill
              tone={
                hasRevokedSource
                  ? "danger"
                  : hasPendingSource
                    ? "warn"
                    : "neutral"
              }
            >
              {sourceCount}
            </Pill>
          ) : null}
        </span>
      ),
    },
    {
      id: "evidence",
      label: (
        <span className="inline-flex items-center gap-1.5">
          {i18nT("Evidence")}
          {evidenceCount > 0 ? (
            <Pill tone={hasBlockedEvidence ? "warn" : "neutral"}>
              {evidenceCount}
            </Pill>
          ) : null}
        </span>
      ),
    },
  ];

  const copyLink = () => {
    if (!link) return;
    void navigator.clipboard
      .writeText(link)
      .then(() => {
        setCopied(true);
        if (copyTimer.current !== null) window.clearTimeout(copyTimer.current);
        copyTimer.current = window.setTimeout(() => setCopied(false), 1800);
        toast.success(i18nT("Link copied"));
      })
      .catch(() => toast.error(i18nT("The link could not be copied.")));
  };

  const dataSummary =
    sourceCount === 0 && evidenceCount === 0
      ? i18nT("Reads this project only.")
      : i18nT(
          "{sources, plural, =0 {No extra source projects} one {# source project} other {# source projects}} · {docs, plural, =0 {no evidence documents} one {# evidence document} other {# evidence documents}}",
          { sources: sourceCount, docs: evidenceCount },
        );

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="h-[min(85dvh,40rem)] grid-rows-[auto_auto_minmax(0,1fr)_auto] gap-0 overflow-hidden p-0 sm:max-w-xl"
        // Focus the dialog itself rather than its first control: the copy
        // button would otherwise open its tooltip mid-animation, measured
        // against a position the dialog is still zooming away from.
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          (event.currentTarget as HTMLElement).focus();
        }}
      >
        <DialogHeader className="gap-1 px-5 pt-5 pb-3 pr-11 text-left">
          <DialogTitle className="flex flex-wrap items-center gap-2 text-base font-semibold leading-snug">
            <span>{i18nT("Public link")}</span>
            <Pill tone="neutral">{accessBadge}</Pill>
          </DialogTitle>
          <DialogDescription className="text-xs text-muted-foreground">
            {appName} ·{" "}
            {i18nT("Revision {value0}, published {value1}", {
              value0: publication.revision,
              value1: formatDateTime(publication.published_at),
            })}
          </DialogDescription>
        </DialogHeader>

        <div className="border-b border-border/60 px-5">
          <TabStrip<DialogTab>
            label={i18nT("Public link sections")}
            idPrefix={tabIdPrefix}
            value={tab}
            onChange={selectTab}
            tabs={tabs}
          />
        </div>

        <div className="min-h-0 overflow-y-auto px-5 py-4 text-sm">
          {tab === "overview" ? (
            <div
              role="tabpanel"
              id={`${tabIdPrefix}-panel`}
              aria-labelledby={`${tabIdPrefix}-tab-overview`}
              className="space-y-4"
            >
              {hasUnpublishedChanges || hasWritebackWarnings ? (
                <div className="space-y-2">
                  {hasUnpublishedChanges ? (
                    <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-800 dark:text-amber-300">
                      {i18nT(
                        "The saved app is at revision {value0}. Republish to serve it.",
                        { value0: currentRevision },
                      )}
                    </div>
                  ) : null}
                  {hasWritebackWarnings ? (
                    <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-3 py-1.5">
                      {writeback}
                    </div>
                  ) : null}
                </div>
              ) : null}

              {link ? (
                <div className="flex items-center gap-1.5 rounded-xl border border-border/70 bg-surface-sunken py-1.5 pl-3 pr-1.5">
                  <code
                    title={link}
                    className="min-w-0 flex-1 truncate font-mono text-xs text-foreground select-all"
                  >
                    {link}
                  </code>
                  <ShellTooltip label={defineSourceText("Open link")}>
                    <Button
                      asChild
                      variant="ghost"
                      size="icon-xs"
                      aria-label={i18nT("Open link")}
                    >
                      <a href={link} target="_blank" rel="noopener noreferrer">
                        <IconExternalLink />
                      </a>
                    </Button>
                  </ShellTooltip>
                  <ShellTooltip label={defineSourceText("Copy link")}>
                    <Button
                      type="button"
                      variant="outline"
                      size="xs"
                      aria-label={i18nT("Copy link")}
                      onClick={copyLink}
                    >
                      {copied ? <IconCheck /> : <IconCopy />}
                      {copied ? i18nT("Copied") : i18nT("Copy")}
                    </Button>
                  </ShellTooltip>
                </div>
              ) : (
                <div className="rounded-xl border border-border/60 bg-surface-sunken px-3.5 py-2.5 text-xs text-muted-foreground">
                  {i18nT(
                    "This link can no longer be shown. Revoke it and publish again for a new link.",
                  )}
                </div>
              )}

              <PublishedAppAddress
                workspaceId={workspaceId}
                appName={appName}
                publication={publication}
                canManageCustomDomains={canManageCustomDomains}
                disabled={busy}
                onSaved={onUpdatePublication}
                onRenamed={onRenamed}
              />

              <div className="divide-y divide-border/60 rounded-xl border border-border/60 bg-background">
                <div className="flex items-start justify-between gap-4 px-3.5 py-3">
                  <div className="min-w-0 space-y-0.5">
                    <div className="text-label font-medium text-foreground">
                      {i18nT("Who can open")}
                    </div>
                    <p className="text-xs leading-relaxed text-muted-foreground">
                      {accessDescription}
                    </p>
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    size="xs"
                    className="mt-0.5 shrink-0"
                    disabled={busy}
                    onClick={onChangeAccess}
                  >
                    <IconLock />
                    {i18nT("Change access")}
                  </Button>
                </div>

                <div className="flex items-center justify-between gap-4 px-3.5 py-3">
                  <div className="min-w-0 space-y-0.5">
                    <div className="text-label font-medium text-foreground">
                      {i18nT("Data & sources")}
                    </div>
                    <p className="text-xs leading-relaxed text-muted-foreground">
                      {dataSummary}
                    </p>
                  </div>
                  <AppDataLink
                    projectId={projectId}
                    workspaceId={workspaceId}
                    variant="text"
                  />
                </div>
              </div>
            </div>
          ) : null}

          {tab === "appearance" ? (
            <div
              role="tabpanel"
              id={`${tabIdPrefix}-panel`}
              aria-labelledby={`${tabIdPrefix}-tab-appearance`}
              className="space-y-3"
            >
              <PublishedAppLook look={look} colorScheme={colorScheme} />
              <PublishedAppBadgeSetting
                workspaceId={workspaceId}
                shown={publication.badge_shown}
                onSaved={onUpdatePublication}
              />
            </div>
          ) : null}

          {visited.has("sources") ? (
            <div
              role="tabpanel"
              id={tab === "sources" ? `${tabIdPrefix}-panel` : undefined}
              aria-labelledby={`${tabIdPrefix}-tab-sources`}
              hidden={tab !== "sources"}
            >
              <PublishedAppSources
                key={publication.sources
                  .map((s) => `${s.project_id}:${s.status}`)
                  .join()}
                workspaceId={workspaceId}
                appProjectId={projectId}
                declared={publication.sources}
                onSaved={onUpdatePublication}
              />
            </div>
          ) : null}

          {visited.has("evidence") ? (
            <div
              role="tabpanel"
              id={tab === "evidence" ? `${tabIdPrefix}-panel` : undefined}
              aria-labelledby={`${tabIdPrefix}-tab-evidence`}
              hidden={tab !== "evidence"}
            >
              <PublishedAppEvidenceDocuments
                key={`evidence:${publication.evidence_documents
                  .map((d) => `${d.document_id}:${d.released}`)
                  .join()}`}
                workspaceId={workspaceId}
                projectIds={[
                  projectId,
                  ...publication.viewer_source_project_ids,
                ]}
                released={publication.evidence_documents}
                onSaved={onUpdatePublication}
              />
            </div>
          ) : null}

          {error ? (
            <div className="mt-3">
              <ErrorNote>{error}</ErrorNote>
            </div>
          ) : null}
        </div>

        <DialogFooter className="flex-row items-center justify-between gap-2 border-t border-border/60 bg-surface-sunken/40 px-5 py-3 sm:justify-between">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
            disabled={busy}
            onClick={onRevoke}
          >
            <IconWorldOff />
            {i18nT("Revoke")}
          </Button>
          <Button
            type="button"
            size="sm"
            disabled={busy}
            onClick={onRepublish}
          >
            <IconRefresh className={busy ? "animate-spin" : undefined} />
            {i18nT("Republish revision {value0}", {
              value0: currentRevision,
            })}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
