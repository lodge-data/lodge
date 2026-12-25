import { useCallback, useEffect, useMemo, useState } from "react";
import { IconTrash } from "@tabler/icons-react";
import { toast } from "sonner";
import { ApiRequestError } from "@/api/client";
import { Badge } from "@/components/ui/badge";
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
import { Separator } from "@/components/ui/separator";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  createPublication,
  deletePublication,
  listPublications,
  type PublicationSourceType,
  type PublicationVisibility,
  type PublishedDataset,
} from "./api";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

interface PublishDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: string;
  sourceType: PublicationSourceType;
  sourceId: string;
  sourceName: string;
  /** If the publish originates from a chat seeded from an existing
   *  artifact, pass the conversation id so the new row auto-links
   *  into the lineage DAG via parent_publication_id. */
  fromConversationId?: string | null;
}

export function PublishDialog({
  open,
  onOpenChange,
  projectId,
  sourceType,
  sourceId,
  sourceName,
  fromConversationId,
}: PublishDialogProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const entitlements = useProjectEntitlements(projectId);

  const [publications, setPublications] = useState<PublishedDataset[]>([]);
  const [loading, setLoading] = useState(false);
  const [label, setLabel] = useState("");
  const [description, setDescription] = useState("");
  const [visibility, setVisibility] =
    useState<PublicationVisibility>("personal");
  const [submitting, setSubmitting] = useState(false);

  const canPublishOrg = entitlements.has("publication.org.publish");

  // Scope to publications of *this specific source* — the project-level
  // listing may include snapshots of other workspaces of the same type.
  const mySourcePublications = useMemo(
    () => publications.filter((p) => p.source_id === sourceId),
    [publications, sourceId],
  );

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const rows = await listPublications(projectId, sourceType);
      setPublications(rows);
    } catch (err) {
      const msg =
        err instanceof ApiRequestError
          ? (err.detail ?? err.message)
          : "Failed to load publications";
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  }, [projectId, sourceType]);

  useEffect(() => {
    if (!open) return;
    setLabel("");
    setDescription("");
    // Personal is the safe default. Admins can opt into org-wide.
    setVisibility("personal");
    void refresh();
  }, [open, refresh]);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!label.trim()) {
      toast.error(i18nT("Label is required"));
      return;
    }
    setSubmitting(true);
    try {
      await createPublication(projectId, {
        source_type: sourceType,
        source_id: sourceId,
        visibility,
        label: label.trim(),
        description: description.trim() || null,
        from_conversation_id: fromConversationId ?? null,
      });
      toast.success(
        visibility === "org"
          ? i18nT("Published to the team")
          : i18nT("Published for yourself"),
      );
      setLabel("");
      setDescription("");
      await refresh();
    } catch (err) {
      const msg =
        err instanceof ApiRequestError
          ? (err.detail ?? err.message)
          : "Failed to publish";
      toast.error(msg);
    } finally {
      setSubmitting(false);
    }
  };

  const handleUnpublish = async (pub: PublishedDataset) => {
    const ok = await confirm({
      title: i18nT("Unpublish this snapshot?"),
      description: defineText(
        '"{value0}" will be removed from the chat agent immediately. Drafts are unaffected.',
        { value0: pub.label },
      ),
      confirmLabel: i18nT("Unpublish"),
      variant: "destructive",
    });
    if (!ok) return;
    try {
      await deletePublication(pub.id);
      toast.success(i18nT("Unpublished"));
      await refresh();
    } catch (err) {
      const msg =
        err instanceof ApiRequestError
          ? (err.detail ?? err.message)
          : "Failed to unpublish";
      toast.error(msg);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>
            {i18nT("Publish &quot; {value0} &quot;", { value0: sourceName })}
          </DialogTitle>
          <DialogDescription>
            {i18nT(
              "Published snapshots are what the chat agent can read. Drafts stay private to the workspace until you publish.",
            )}
          </DialogDescription>
        </DialogHeader>

        <section className="space-y-2">
          <h3 className="text-sm font-semibold">
            {i18nT("Current publications")}
          </h3>
          {loading && mySourcePublications.length === 0 ? (
            <p className="text-xs text-muted-foreground">{i18nT("Loading…")}</p>
          ) : mySourcePublications.length === 0 ? (
            <p className="text-xs text-muted-foreground">
              {i18nT("Nothing published yet for this workspace.")}
            </p>
          ) : (
            <ul className="max-h-48 space-y-1.5 overflow-y-auto pr-1">
              {mySourcePublications.map((pub) => (
                <li
                  key={pub.id}
                  className="flex items-center gap-2 rounded-md border px-2 py-1.5"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-sm font-medium">
                        {pub.label}
                      </span>
                      <Badge
                        variant={
                          pub.visibility === "org" ? "default" : "secondary"
                        }
                        className="shrink-0"
                      >
                        {pub.visibility === "org"
                          ? i18nT("Team")
                          : i18nT("Personal")}
                      </Badge>
                    </div>
                    <div className="text-caption text-muted-foreground">
                      {new Date(pub.created_at).toLocaleString(
                        getActiveLocale(),
                      )}
                    </div>
                  </div>
                  <Button
                    variant="ghost"
                    size="icon-xs"
                    onClick={() => void handleUnpublish(pub)}
                    aria-label={i18nT("Unpublish")}
                  >
                    <IconTrash className="h-3.5 w-3.5 text-destructive" />
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </section>

        <Separator />

        <form onSubmit={handleSubmit} className="space-y-3">
          <h3 className="text-sm font-semibold">
            {i18nT("Publish a new snapshot")}
          </h3>
          <div className="space-y-1">
            <label htmlFor="publish-label" className="text-xs font-medium">
              {i18nT("Label")}
            </label>
            <Input
              id="publish-label"
              value={label}
              onChange={(event) => setLabel(event.target.value)}
              placeholder={i18nT("e.g. Round 2 coding — April 2026")}
              maxLength={512}
              required
            />
          </div>
          <div className="space-y-1">
            <label
              htmlFor="publish-description"
              className="text-xs font-medium"
            >
              {i18nRich("Description <tag0> {value0} </tag0>", {
                value0: i18nT("(optional)"),
                tag0: (chunks) => (
                  <span className="text-muted-foreground">{chunks}</span>
                ),
              })}
            </label>
            <textarea
              id="publish-description"
              value={description}
              onChange={(event) => setDescription(event.target.value)}
              rows={2}
              maxLength={4096}
              placeholder={i18nT("What's in this snapshot?")}
              className="w-full rounded-md border bg-transparent px-2 py-1 text-sm outline-none focus:ring-2 focus:ring-ring"
            />
          </div>
          <fieldset className="space-y-1">
            <legend className="text-xs font-medium">
              {i18nT("Who can see it")}
            </legend>
            <div className="flex gap-4">
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="radio"
                  name="visibility"
                  value="personal"
                  checked={visibility === "personal"}
                  onChange={() => setVisibility("personal")}
                />
                {i18nT("Just me")}
              </label>
              <label
                className={`flex items-center gap-2 text-sm ${
                  !canPublishOrg ? "text-muted-foreground" : ""
                }`}
                title={
                  !canPublishOrg
                    ? i18nT("Your role cannot publish to the whole project")
                    : undefined
                }
              >
                <input
                  type="radio"
                  name="visibility"
                  value="org"
                  checked={visibility === "org"}
                  disabled={!canPublishOrg}
                  onChange={() => setVisibility("org")}
                />
                {i18nT("Everyone in the project")}
              </label>
            </div>
          </fieldset>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={() => onOpenChange(false)}
              disabled={submitting}
            >
              {i18nT("Close")}
            </Button>
            <Button type="submit" disabled={submitting || !label.trim()}>
              {submitting ? i18nT("Publishing…") : i18nT("Publish")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
