import type { AssetKind } from "@/modules/workspace/api";
import { formatLocatorBreadcrumb } from "@/modules/workspace/assetLocators";
import { defineText, type LocalizedText } from "@/lib/i18n";

/**
 * Per-AssetKind registry for the citation UI surface (lineage
 * redesign).
 *
 * Every backend ``AssetKind`` must have an entry here — drift is
 * caught by ``backend/tests/unit/ontology/test_citation_kind_registry_parity.py``.
 * That contract turns "did we remember to add citations to this new
 * workspace?" into a failing CI signal instead of a UX bug found
 * months later.
 *
 * Status semantics:
 *
 * - ``"wired"``: the kind's detail surface (info page or workspace
 *   inspector) renders ``<AssetCitationsSection />`` or
 *   ``<CitationsList />`` today. Adding citations to a new
 *   ``wired`` kind is "drop the section into the surface and add
 *   the entry here."
 * - ``"deferred"``: the kind has a surface where citations belong,
 *   but the panel is blocked by a named product or architecture
 *   dependency. ``rationale`` MUST describe that dependency.
 * - ``"none"``: citations don't apply to this kind. ``rationale`` MUST
 *   describe why (e.g., backend-only kind, config object with no
 *   user-facing inspector).
 *
 * ``locatorLabel`` is the human-readable name of this kind's
 * locator unit ("paragraph", "row", "layer", ...). ``formatLocator``
 * turns a JSON locator value into a one-line compact summary the
 * ``<CitationsList />`` row renders.
 */

export type CitationSurfaceStatus = "wired" | "deferred" | "none";

export interface CitationKindConfig {
  status: CitationSurfaceStatus;
  /** Human-readable name of the natural locator unit for this kind. */
  locatorLabel: LocalizedText;
  /** Render a locator JSON value as a one-line summary, or null
   *  when the locator carries nothing useful to display. */
  formatLocator: (locator: Record<string, unknown> | null) => string | null;
  /** Required for ``deferred`` and ``none``. Explains the status. */
  rationale?: string;
}

// --- per-kind locator formatters ---------------------------------------------

function formatRowsLocator(
  locator: Record<string, unknown> | null,
): string | null {
  return formatLocatorBreadcrumb("datatable", locator);
}

function formatParagraphLocator(
  locator: Record<string, unknown> | null,
): string | null {
  return formatLocatorBreadcrumb("document", locator);
}

function formatFileLocator(
  locator: Record<string, unknown> | null,
): string | null {
  return formatLocatorBreadcrumb("file", locator);
}

function formatNodeLocator(
  locator: Record<string, unknown> | null,
): string | null {
  return formatLocatorBreadcrumb("network_workspace", locator);
}

function formatEntityLocator(
  locator: Record<string, unknown> | null,
): string | null {
  return formatLocatorBreadcrumb("entity", locator);
}

function formatOntologyLocator(
  locator: Record<string, unknown> | null,
): string | null {
  return formatLocatorBreadcrumb("ontology_workspace", locator);
}

function formatSpreadsheetLocator(
  locator: Record<string, unknown> | null,
): string | null {
  return formatLocatorBreadcrumb("spreadsheet_workspace", locator);
}

function formatPublicationLocator(
  locator: Record<string, unknown> | null,
): string | null {
  return formatLocatorBreadcrumb("published_dataset", locator);
}

function formatTransformLocator(
  locator: Record<string, unknown> | null,
): string | null {
  return formatLocatorBreadcrumb("transform", locator);
}

function formatNoLocator(): string | null {
  return null;
}

// --- registry ----------------------------------------------------------------

export const CITATION_KIND_REGISTRY: Record<AssetKind, CitationKindConfig> = {
  entity: {
    status: "wired",
    locatorLabel: defineText("property"),
    formatLocator: formatEntityLocator,
  },
  ontology_operation: {
    status: "none",
    locatorLabel: defineText("n/a"),
    formatLocator: formatNoLocator,
    rationale:
      "Operation runs are execution audit records, not direct citation targets.",
  },
  tabular_ontology_mapping: {
    status: "none",
    locatorLabel: defineText("n/a"),
    formatLocator: formatNoLocator,
    rationale:
      "Ontology mappings are internal projection configuration, not a direct citation target.",
  },
  connector: {
    status: "none",
    locatorLabel: defineText("n/a"),
    formatLocator: formatNoLocator,
    rationale:
      "Connector is a lineage root/configuration object, not a citeable data surface.",
  },
  document: {
    status: "wired",
    locatorLabel: defineText("paragraph"),
    formatLocator: formatParagraphLocator,
  },
  file: {
    status: "wired",
    locatorLabel: defineText("file location"),
    formatLocator: formatFileLocator,
  },
  video: {
    status: "wired",
    locatorLabel: defineText("time range"),
    formatLocator: (locator) => formatLocatorBreadcrumb("video", locator),
  },
  video_workspace: {
    status: "wired",
    locatorLabel: defineText("time range"),
    formatLocator: (locator) =>
      formatLocatorBreadcrumb("video_workspace", locator),
  },
  datatable: {
    status: "wired",
    locatorLabel: defineText("row"),
    formatLocator: formatRowsLocator,
  },
  document_workspace: {
    status: "wired",
    locatorLabel: defineText("section"),
    formatLocator: formatNoLocator,
  },
  network_workspace: {
    status: "wired",
    locatorLabel: defineText("node"),
    formatLocator: formatNodeLocator,
  },
  network_mapping: {
    status: "none",
    locatorLabel: defineText("n/a"),
    formatLocator: formatNoLocator,
    rationale:
      "NetworkMapping is a config object describing how DataTables become a network graph. It has no user-facing inspector and is not a citation target.",
  },
  spreadsheet_workspace: {
    status: "wired",
    locatorLabel: defineText("cell range"),
    formatLocator: formatSpreadsheetLocator,
  },
  published_dataset: {
    status: "wired",
    locatorLabel: defineText("section"),
    formatLocator: formatPublicationLocator,
  },
  transform: {
    status: "wired",
    locatorLabel: defineText("input"),
    formatLocator: formatTransformLocator,
  },
  workflow_automation: {
    status: "wired",
    locatorLabel: defineText("workflow"),
    formatLocator: formatNoLocator,
  },
  ontology_workspace: {
    status: "wired",
    locatorLabel: defineText("definition"),
    formatLocator: formatOntologyLocator,
  },
  ontology_studio: {
    status: "wired",
    locatorLabel: defineText("definition"),
    formatLocator: formatOntologyLocator,
  },
  app_workspace: {
    status: "wired",
    locatorLabel: defineText("app revision"),
    formatLocator: formatNoLocator,
  },
  model: {
    status: "wired",
    locatorLabel: defineText("Version"),
    formatLocator: formatNoLocator,
  },
  // ``conversation`` is exempt — backend-only AssetKind that the
  // frontend type union doesn't include (see BACKEND_ONLY_KINDS).
};

/** Return a locator formatter for the given AssetKind. Falls back
 *  to a compact JSON dump if the kind isn't keyed — which shouldn't
 *  happen because the parity test catches drift. */
export function citationLocatorFormatter(
  kind: AssetKind,
): (locator: Record<string, unknown> | null) => string | null {
  const cfg = CITATION_KIND_REGISTRY[kind];
  return cfg?.formatLocator ?? formatNoLocator;
}

/** Whether a kind has a citation UI surface wired today. Surfaces
 *  with status="deferred" or "none" report ``false``; callers that
 *  optionally render citation UI can check this and skip cleanly
 *  rather than rendering an always-empty section. */
export function citationSurfaceIsWired(kind: AssetKind): boolean {
  return CITATION_KIND_REGISTRY[kind]?.status === "wired";
}
