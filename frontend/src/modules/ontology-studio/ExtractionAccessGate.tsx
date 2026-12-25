import { IconLock } from "@tabler/icons-react";

import { useI18n } from "@/lib/i18n";

/**
 * Shown in place of the Extraction section's console and tabs when the
 * caller can read the project (they reached this pane) but not its
 * ontology build internals (``ontology.build.read``) -- an analyst,
 * reviewer, or decision authority whose role does not extend to extraction
 * job control. A plain explanation, not the raw "Project not found" the
 * admin routes return to avoid disclosing project existence to outsiders.
 */
export function ExtractionAccessDenied() {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex h-full flex-col items-center justify-center gap-2 p-8 text-center">
      <IconLock className="h-6 w-6 text-muted-foreground" aria-hidden="true" />
      <p className="text-sm font-medium">
        {i18nT("Extraction internals aren't part of your role on this project")}
      </p>
      <p className="max-w-sm text-xs text-muted-foreground">
        {i18nT(
          "Document sources, extraction runs, and entity build status are visible to project roles that manage ontology build. Ask a project admin for access if you need it.",
        )}
      </p>
    </div>
  );
}
