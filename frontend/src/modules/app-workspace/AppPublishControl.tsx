import { useCallback, useEffect, useState } from "react";
import { IconLock, IconWorld } from "@tabler/icons-react";
import { extractErrorMessage } from "@/api/response";
import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useConfirm } from "@/providers/ConfirmProvider";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { usePublishedAppLook } from "./usePublishedAppLook";
import {
  buildAndPublishPublicApp,
  fetchPublicAppPublication,
  revokePublicApp,
  type PublicAppPublicationState,
} from "./appPublication";
import { SUBDOMAIN_PATTERN, slugifySubdomain } from "./publicAppSubdomain";
import {
  fetchAccess,
  saveAccess,
  workspaceAccessPath,
  type AccessRead,
} from "./publicAppAccess";
import { PublicAppAccessWalkthrough } from "./PublicAppAccessWalkthrough";
import { PublicAppLinkDialog } from "./PublicAppLinkDialog";
import { SourceProjectChoices, SourceProjectsReview } from "./PublicAppSources";
import { VisitorsCanSee } from "./PublicAppVisitorsSummary";
import { CustomDomainsLink, SubdomainInput } from "./PublishedAppAddress";
import { reviewNeedsAttention } from "./writeback-review/model";
import { WritebackReviewButton } from "./writeback-review/WritebackReviewButton";

/**
 * Publish this app to anyone with its link or to its own signed-in users, copy
 * the link, change who may open it, republish the current revision, or revoke
 * it. Shown to callers who may manage it (`app.write` and
 * `ontology.data.read` on the project, and the tenant's
 * `tenant.integration.manage`); the server decides and reports `can_manage`.
 */
export function AppPublishControl({
  workspaceId,
  projectId,
  appName,
  currentRevision,
  colorScheme,
  onRenamed,
}: {
  workspaceId: string;
  projectId: string;
  appName: string;
  currentRevision: number;
  colorScheme: "light" | "dark";
  onRenamed?: () => void;
}) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [state, setState] = useState<PublicAppPublicationState | null>(null);
  const [access, setAccess] = useState<AccessRead | null>(null);
  const [loadError, setLoadError] = useState(false);
  const [open, setOpen] = useState(false);
  const [changingAccess, setChangingAccess] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Source projects and optional subdomain chosen while publishing for the first time.
  const [firstSources, setFirstSources] = useState<string[]>([]);
  const [firstSlug, setFirstSlug] = useState("");
  const look = usePublishedAppLook(state?.publication, colorScheme);
  const { reset: resetLook, theme: lookTheme } = look;
  const accessPath = workspaceAccessPath(workspaceId);

  useEffect(() => {
    const controller = new AbortController();
    setState(null);
    setAccess(null);
    setLoadError(false);
    resetLook();
    fetchPublicAppPublication(workspaceId, controller.signal)
      .then(async (next) => {
        const current = next.can_manage
          ? await fetchAccess(accessPath, controller.signal)
          : null;
        if (controller.signal.aborted) return;
        setAccess(current);
        setState(next);
      })
      .catch(() => {
        if (!controller.signal.aborted) setLoadError(true);
      });
    return () => controller.abort();
  }, [accessPath, currentRevision, resetLook, workspaceId]);

  useEffect(() => {
    if (open && !state?.publication) {
      setFirstSlug(slugifySubdomain(appName));
    }
  }, [appName, open, state?.publication]);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    fetchPublicAppPublication(workspaceId, controller.signal)
      .then((latest) => {
        if (controller.signal.aborted) return;
        setState((current) =>
          current && latest.can_manage
            ? {
                ...current,
                writeback_warnings: latest.writeback_warnings,
                writeback_review: latest.writeback_review,
              }
            : latest,
        );
      })
      .catch((failure) => {
        if (!controller.signal.aborted) {
          setError(
            extractErrorMessage(
              failure,
              i18nT("Could not refresh source write-back"),
            ),
          );
        }
      });
    return () => controller.abort();
  }, [open, workspaceId, i18nT]);

  const publish = useCallback(
    async (sourceProjectIds?: string[], subdomainSlug?: string) => {
      setState(
        await (subdomainSlug
          ? buildAndPublishPublicApp(
              workspaceId,
              lookTheme(),
              sourceProjectIds,
              subdomainSlug,
            )
          : buildAndPublishPublicApp(workspaceId, lookTheme(), sourceProjectIds)),
      );
      resetLook();
    },
    [lookTheme, resetLook, workspaceId],
  );

  const republish = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      await publish();
    } catch (failure) {
      setError(
        extractErrorMessage(failure, i18nT("The app could not be published.")),
      );
    } finally {
      setBusy(false);
    }
  }, [i18nT, publish]);

  const revoke = useCallback(async () => {
    const confirmed = await confirm({
      title: defineSourceText("Revoke the public link?"),
      description: defineSourceText(
        "Anyone using the link loses access at once. Publishing again creates a new link.",
      ),
      confirmLabel: defineSourceText("Revoke link"),
      variant: "destructive",
    });
    if (!confirmed) return;
    setBusy(true);
    setError(null);
    try {
      await revokePublicApp(workspaceId);
      setState((current) =>
        current ? { ...current, publication: null } : current,
      );
      resetLook();
      setOpen(false);
    } catch (failure) {
      setError(
        extractErrorMessage(failure, i18nT("The link could not be revoked.")),
      );
    } finally {
      setBusy(false);
    }
  }, [confirm, i18nT, resetLook, workspaceId]);

  if (loadError) return null;
  if (state === null) {
    return (
      <span role="status" aria-label={i18nT("Loading public link")}>
        <Skeleton className="mr-1 h-5 w-5" />
      </span>
    );
  }
  if (!state.can_manage) return null;

  const publication = state.publication;
  const updatePublication = (next: PublicAppPublicationState) =>
    setState((current) => ({
      ...next,
      writeback_warnings: current?.writeback_warnings,
      writeback_review: current?.writeback_review,
    }));
  const reloadReview = async () => {
    const latest = await fetchPublicAppPublication(workspaceId);
    setState((current) =>
      current
        ? {
            ...current,
            writeback_warnings: latest.writeback_warnings,
            writeback_review: latest.writeback_review,
          }
        : current,
    );
    return latest.writeback_review ?? null;
  };
  const writeback = (
    <WritebackReviewButton
      review={state.writeback_review}
      projectId={projectId}
      reload={reloadReview}
    />
  );
  const hasUnpublishedChanges =
    publication !== null && publication.revision !== currentRevision;
  const signedIn =
    access?.mode === "signed_in" ||
    access?.mode === "guest_link" ||
    access?.mode === "organization";
  const closeDialog = (next: boolean) => {
    if (busy) return;
    setOpen(next);
    if (!next) setError(null);
  };

  return (
    <>
      <ShellTooltip
        label={
          hasUnpublishedChanges
            ? defineSourceText(
                "Unpublished changes — click to republish live app",
              )
            : publication
              ? defineSourceText("Public link")
              : defineSourceText("Publish")
        }
      >
        <Button
          type="button"
          variant="ghost"
          size={hasUnpublishedChanges ? "xs" : "icon-xs"}
          className={
            hasUnpublishedChanges
              ? "border border-amber-500/45 bg-amber-500/12 text-amber-800 hover:bg-amber-500/20 dark:text-amber-300"
              : publication
                ? "text-primary"
                : undefined
          }
          aria-label={
            hasUnpublishedChanges
              ? i18nT("Unpublished changes — republish")
              : publication
                ? i18nT("Public link")
                : i18nT("Publish")
          }
          onClick={() => setOpen(true)}
        >
          {publication && signedIn ? <IconLock /> : <IconWorld />}
          {hasUnpublishedChanges ? <span>{i18nT("Unpublished")}</span> : null}
        </Button>
      </ShellTooltip>

      {publication ? (
        <PublicAppLinkDialog
          open={open && !changingAccess}
          onOpenChange={closeDialog}
          workspaceId={workspaceId}
          projectId={projectId}
          appName={appName}
          currentRevision={currentRevision}
          colorScheme={colorScheme}
          publication={publication}
          canManageCustomDomains={Boolean(state.can_manage_custom_domains)}
          access={access}
          look={look}
          writeback={writeback}
          hasWritebackWarnings={reviewNeedsAttention(state.writeback_review)}
          busy={busy}
          error={error}
          onChangeAccess={() => setChangingAccess(true)}
          onRepublish={() => void republish()}
          onRevoke={() => void revoke()}
          onUpdatePublication={updatePublication}
          onRenamed={onRenamed}
        />
      ) : null}

      <PublicAppAccessWalkthrough
        open={publication ? open && changingAccess : open}
        onOpenChange={(next) => {
          if (publication) setChangingAccess(next);
          else setOpen(next);
        }}
        title={
          publication
            ? i18nT("Who can open {value0}", { value0: appName })
            : i18nT("Publish {value0}", { value0: appName })
        }
        kind="hosted"
        initial={access}
        testPath={`${accessPath}/test`}
        trailingSteps={
          publication
            ? []
            : [
                {
                  label: i18nT("What visitors can see"),
                  render: (mode) => (
                    <VisitorsCanSee mode={mode} projectId={projectId} />
                  ),
                },
                {
                  label: i18nT("Source projects"),
                  render: () => (
                    <SourceProjectChoices
                      appProjectId={projectId}
                      selected={firstSources}
                      onChange={setFirstSources}
                      declared={[]}
                    />
                  ),
                },
                ...(state.subdomain_base
                  ? [
                      {
                        label: i18nT("Web address"),
                        render: () => {
                          const base = state.subdomain_base!;
                          const normalized = firstSlug.trim().toLowerCase();
                          return (
                            <div className="space-y-3">
                              <div className="space-y-1.5">
                                <div className="flex items-center justify-between gap-2">
                                  <label
                                    htmlFor={`first-pub-subdomain-${workspaceId}`}
                                    className="text-label font-medium text-foreground"
                                  >
                                    {i18nT("Subdomain")}
                                  </label>
                                  {state.can_manage_custom_domains ? (
                                    <CustomDomainsLink />
                                  ) : null}
                                </div>
                                <SubdomainInput
                                  id={`first-pub-subdomain-${workspaceId}`}
                                  value={firstSlug}
                                  base={base}
                                  placeholder={slugifySubdomain(appName) || "my-app"}
                                  onChange={setFirstSlug}
                                />
                                <p className="text-xs text-muted-foreground">
                                  {normalized
                                    ? i18nT("Will be live at https://{value0}.{value1}", {
                                        value0: normalized,
                                        value1: base,
                                      })
                                    : i18nT(
                                        "Leave blank to publish with a private Lodge link.",
                                      )}
                                </p>
                              </div>
                            </div>
                          );
                        },
                        problem: () => {
                          const normalized = firstSlug.trim().toLowerCase();
                          return normalized && !SUBDOMAIN_PATTERN.test(normalized)
                            ? defineSourceText(
                                "Use 2–63 lowercase letters, digits, or hyphens (cannot start or end with a hyphen).",
                              )
                            : null;
                        },
                      },
                    ]
                  : []),
              ]
        }
        review={
          publication ? (
            access?.mode === "organization" ? (
              <p className="text-muted-foreground">
                {i18nT(
                  "If you open this app to anyone with the link, it gets a new link and the current link stops working.",
                )}
              </p>
            ) : null
          ) : (
            <div className="space-y-1">
              <p>
                {i18nT(
                  "Lodge builds the saved revision {value0} of {value1} and publishes it at a new public link.",
                  { value0: currentRevision, value1: appName },
                )}
              </p>
              {state.subdomain_base && firstSlug.trim() ? (
                <p className="font-mono text-xs text-foreground">
                  https://{firstSlug.trim().toLowerCase()}.{state.subdomain_base}
                </p>
              ) : null}
              <p className="text-xs text-muted-foreground">
                {i18nT("Later saves are not public until you republish.")}
              </p>
              {error && (
                <p role="alert" className="text-xs text-destructive">
                  {error}
                </p>
              )}
              {writeback}
              <SourceProjectsReview selected={firstSources} />
            </div>
          )
        }
        submitLabel={publication ? i18nT("Save") : i18nT("Publish")}
        submitIcon={<IconWorld className="h-4 w-4" />}
        onSubmit={async (update) => {
          // Access first, so a new publication is never served more widely
          // than chosen, even for a moment.
          setAccess(await saveAccess(accessPath, update));
          if (!publication) {
            const normalized = state.subdomain_base
              ? firstSlug.trim().toLowerCase() || undefined
              : undefined;
            if (normalized) await publish(firstSources, normalized);
            else await publish(firstSources);
          }
          // Opening an organization app to anyone retires its link: show the
          // link the server serves now, never the one that stopped working.
          else setState(await fetchPublicAppPublication(workspaceId));
        }}
      />
    </>
  );
}
