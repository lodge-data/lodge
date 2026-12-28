import { useEffect, useState } from "react";
import { IconExternalLink } from "@tabler/icons-react";
import { toast } from "sonner";
import { extractErrorMessage } from "@/api/response";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import { renameAsset } from "@/modules/asset-info/api";
import {
  updatePublicAppSubdomain,
  type PublicAppPublication,
  type PublicAppPublicationState,
} from "./appPublication";
import { SUBDOMAIN_PATTERN, slugifySubdomain } from "./publicAppSubdomain";

export function SubdomainInput({
  id,
  value,
  base,
  placeholder,
  disabled,
  onChange,
  onSubmit,
}: {
  id: string;
  value: string;
  base: string;
  placeholder?: string;
  disabled?: boolean;
  onChange: (next: string) => void;
  onSubmit?: () => void;
}) {
  return (
    <div className="flex h-8 min-w-0 flex-1 items-center rounded-md border border-input bg-background focus-within:ring-1 focus-within:ring-ring">
      <input
        id={id}
        value={value}
        disabled={disabled}
        maxLength={63}
        placeholder={placeholder || "my-app"}
        autoComplete="off"
        spellCheck={false}
        className="h-full min-w-0 flex-1 bg-transparent px-2.5 font-mono text-xs text-foreground outline-none placeholder:text-muted-foreground"
        onChange={(event) => onChange(event.target.value.toLowerCase())}
        onKeyDown={(event) => {
          if (event.key === "Enter" && onSubmit) {
            event.preventDefault();
            onSubmit();
          }
        }}
      />
      <span className="shrink-0 border-l border-border/60 bg-muted/40 px-2 font-mono text-xs text-muted-foreground leading-8">
        .{base}
      </span>
    </div>
  );
}

export function CustomDomainsLink() {
  const { t: i18nT } = useI18n();
  return (
    <a
      href="/admin/custom-domains"
      target="_blank"
      rel="noopener noreferrer"
      className="inline-flex items-center gap-1 text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
    >
      {i18nT("Use your own domain")}
      <IconExternalLink className="h-3 w-3" />
    </a>
  );
}

/**
 * Compact inline rows for naming a published app and claiming a clean
 * `<slug>.<base>` subdomain right inside the Publish dialog.
 */
export function PublishedAppAddress({
  workspaceId,
  appName,
  publication,
  canManageCustomDomains = false,
  disabled,
  onSaved,
  onRenamed,
}: {
  workspaceId: string;
  appName: string;
  publication: PublicAppPublication;
  canManageCustomDomains?: boolean;
  disabled: boolean;
  onSaved: (next: PublicAppPublicationState) => void;
  onRenamed?: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [nameDraft, setNameDraft] = useState(appName);
  const [savingName, setSavingName] = useState(false);
  const [nameError, setNameError] = useState<string | null>(null);

  const currentSlug = publication.subdomain_slug ?? "";
  const [slugDraft, setSlugDraft] = useState(currentSlug);
  const [savingSlug, setSavingSlug] = useState(false);
  const [slugError, setSlugError] = useState<string | null>(null);

  useEffect(() => {
    setNameDraft(appName);
    setNameError(null);
  }, [appName]);

  useEffect(() => {
    setSlugDraft(currentSlug);
    setSlugError(null);
  }, [currentSlug]);

  const trimmedName = nameDraft.trim();
  const nameChanged = trimmedName.length > 0 && trimmedName !== appName;

  const normalizedSlug = slugDraft.trim().toLowerCase();
  const slugChanged = normalizedSlug !== currentSlug;
  const suggestedSlug = slugifySubdomain(appName);

  const saveName = async () => {
    if (!trimmedName || !nameChanged) return;
    setSavingName(true);
    setNameError(null);
    try {
      await renameAsset("app_workspace", workspaceId, trimmedName);
      toast.success(i18nT("App renamed"));
      onRenamed?.();
    } catch (failure) {
      setNameError(
        extractErrorMessage(failure, i18nT("Could not rename app.")),
      );
    } finally {
      setSavingName(false);
    }
  };

  const saveSlug = async (nextSlug: string | null) => {
    if (nextSlug !== null && !SUBDOMAIN_PATTERN.test(nextSlug)) {
      setSlugError(
        i18nT(
          "Use 2–63 lowercase letters, digits, or hyphens (cannot start or end with a hyphen).",
        ),
      );
      return;
    }
    setSavingSlug(true);
    setSlugError(null);
    try {
      const updated = await updatePublicAppSubdomain(workspaceId, nextSlug);
      onSaved(updated);
      toast.success(
        nextSlug ? i18nT("Subdomain saved") : i18nT("Subdomain cleared"),
      );
    } catch (failure) {
      setSlugError(
        extractErrorMessage(failure, i18nT("Could not update subdomain.")),
      );
    } finally {
      setSavingSlug(false);
    }
  };

  const base = publication.subdomain_base ?? null;

  return (
    <div className="divide-y divide-border/60 rounded-xl border border-border/60 bg-background">
      <div className="space-y-1.5 px-3.5 py-3">
        <label
          htmlFor={`pub-app-name-${workspaceId}`}
          className="text-label font-medium text-foreground"
        >
          {i18nT("App name")}
        </label>
        <div className="flex items-center gap-1.5">
          <Input
            id={`pub-app-name-${workspaceId}`}
            value={nameDraft}
            disabled={disabled || savingName}
            maxLength={120}
            className="h-8 flex-1 text-xs"
            onChange={(event) => {
              setNameDraft(event.target.value);
              if (nameError) setNameError(null);
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter" && nameChanged) {
                event.preventDefault();
                void saveName();
              }
            }}
          />
          <Button
            type="button"
            variant="outline"
            size="xs"
            disabled={disabled || savingName || !nameChanged}
            onClick={() => void saveName()}
          >
            {savingName ? i18nT("Saving…") : i18nT("Save")}
          </Button>
        </div>
        {nameError ? (
          <p role="alert" className="text-xs text-destructive">
            {nameError}
          </p>
        ) : null}
      </div>

      {base ? (
        <div className="space-y-1.5 px-3.5 py-3">
          <div className="flex items-center justify-between gap-2">
            <label
              htmlFor={`pub-app-subdomain-${workspaceId}`}
              className="text-label font-medium text-foreground"
            >
              {i18nT("Subdomain")}
            </label>
            {canManageCustomDomains ? <CustomDomainsLink /> : null}
          </div>
          <div className="flex items-center gap-1.5">
            <SubdomainInput
              id={`pub-app-subdomain-${workspaceId}`}
              value={slugDraft}
              base={base}
              placeholder={suggestedSlug || "my-app"}
              disabled={disabled || savingSlug}
              onChange={(next) => {
                setSlugDraft(next);
                if (slugError) setSlugError(null);
              }}
              onSubmit={() => {
                if (slugChanged) void saveSlug(normalizedSlug || null);
              }}
            />
            <Button
              type="button"
              variant="outline"
              size="xs"
              disabled={disabled || savingSlug || !slugChanged}
              onClick={() => void saveSlug(normalizedSlug || null)}
            >
              {savingSlug ? i18nT("Saving…") : i18nT("Save")}
            </Button>
            {currentSlug ? (
              <Button
                type="button"
                variant="ghost"
                size="xs"
                disabled={disabled || savingSlug}
                onClick={() => void saveSlug(null)}
              >
                {i18nT("Clear")}
              </Button>
            ) : null}
          </div>
          {!currentSlug && !slugDraft && suggestedSlug ? (
            <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
              <span>{i18nT("Suggested:")}</span>
              <button
                type="button"
                disabled={disabled || savingSlug}
                className="font-mono text-foreground underline-offset-2 hover:underline"
                onClick={() => {
                  setSlugDraft(suggestedSlug);
                  if (slugError) setSlugError(null);
                }}
              >
                {suggestedSlug}.{base}
              </button>
            </div>
          ) : null}
          {slugError ? (
            <p role="alert" className="text-xs text-destructive">
              {slugError}
            </p>
          ) : null}
        </div>
      ) : canManageCustomDomains ? (
        <div className="flex items-center justify-between gap-2 px-3.5 py-2.5">
          <span className="text-xs text-muted-foreground">
            {i18nT("Custom domain")}
          </span>
          <CustomDomainsLink />
        </div>
      ) : null}
    </div>
  );
}
