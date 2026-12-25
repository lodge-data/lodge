import {
  ShellExternalLinkIcon,
  ShellFileTextIcon,
} from "@/components/layout/ShellIcons";
import { formatBytes } from "@/lib/format";
import type { DeliveredArtifact } from "./deliveredArtifacts";
import { useI18n } from "@/lib/i18n";
import { assetOpenPath } from "@/modules/workspace/useOpenAsset";

export function DeliveredArtifactCard({
  artifact,
  projectId,
}: {
  artifact: DeliveredArtifact;
  projectId: string | null;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const href = artifactHref(projectId, artifact);
  const subtitle = [
    artifact.filename && artifact.filename !== i18nT(artifact.displayName)
      ? artifact.filename
      : null,
    artifact.sizeBytes ? formatBytes(artifact.sizeBytes) : null,
    artifact.renderedPages
      ? i18nT("{count, plural, one {# page} other {# pages}}", {
          count: artifact.renderedPages,
        })
      : null,
  ]
    .filter(Boolean)
    .join(" · ");
  const revised = artifact.version !== null && artifact.version > 1;
  const body = (
    <>
      <span
        className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded border bg-muted text-muted-foreground"
        aria-hidden
      >
        <ShellFileTextIcon className="h-4 w-4" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-xs font-medium text-foreground">
          {i18nT(artifact.displayName)}
        </span>
        {(subtitle || revised) && (
          <span className="flex min-w-0 items-center gap-1 text-caption text-muted-foreground">
            {revised && (
              <span
                className="shrink-0 rounded bg-muted px-1 font-medium"
                title={i18nT("Revision {value0} of this deliverable", {
                  value0: artifact.version,
                })}
              >
                {i18nRich("v {value0}", { value0: artifact.version })}
              </span>
            )}
            {subtitle && <span className="truncate">{subtitle}</span>}
          </span>
        )}
      </span>
      {href && (
        <ShellExternalLinkIcon
          className="h-3.5 w-3.5 shrink-0 text-muted-foreground"
          aria-hidden
        />
      )}
    </>
  );
  if (!href) {
    return (
      <span className="flex max-w-[320px] min-w-0 items-center gap-2.5 rounded-xl border border-border/70 bg-background px-2.5 py-2 text-left">
        {body}
      </span>
    );
  }
  return (
    <a
      href={href}
      className="flex max-w-[320px] min-w-0 items-center gap-2.5 rounded-xl border border-border/70 bg-background px-2.5 py-2 text-left transition-colors hover:bg-muted/50"
      aria-label={i18nT("Open {value0}", {
        value0: i18nT(artifact.displayName),
      })}
      title={i18nT("Open {value0}", { value0: i18nT(artifact.displayName) })}
    >
      {body}
    </a>
  );
}

function artifactHref(
  projectId: string | null,
  artifact: DeliveredArtifact,
): string | null {
  if (!projectId) return null;
  try {
    return assetOpenPath(artifact.assetKind, projectId, artifact.assetId);
  } catch {
    return null;
  }
}
