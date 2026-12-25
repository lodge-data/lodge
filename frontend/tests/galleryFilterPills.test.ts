/**
 * Contract gate for the project Library's user-facing asset types.
 *
 * The gallery's pills render from a server-emitted ``facets[]`` payload
 * driven by ``WorkspaceModule.is_project_scoped``. The frontend allowlist
 * gates which kinds survive a URL round trip and intentionally excludes
 * internal asset types that should not appear as Library folders.
 *
 * What this catches:
 *  - A new user-facing ``AssetKind`` missing from the allowlist.
 *  - An internal or retired kind accidentally exposed in the Library.
 */

import { describe, expect, it } from "vitest";
import { ASSET_KINDS_ALLOWLIST } from "@/modules/workspace/projectWorkspaceFilters";
import type { AssetKind } from "@/modules/workspace/api";

/**
 * Mirror of every Library-visible kind. Compile-time exhaustiveness:
 * if a new ``AssetKind`` lands and is Library-visible, it MUST be
 * added here (and to ``ASSET_KINDS_ALLOWLIST``) -- or the ``Missing`` type
 * below resolves to that literal and the exhaustiveness assertion
 * fails at ``tsc`` time.
 *
 * Internal lineage/configuration kinds stay in the explicit exclusion below.
 */
const GALLERY_KINDS = [
  "entity",
  "datatable",
  "document",
  "file",
  "video",
  "document_workspace",
  "video_workspace",
  "network_workspace",
  "published_dataset",
  "transform",
  "workflow_automation",
  "spreadsheet_workspace",
  "app_workspace",
  "model",
] as const;

type GalleryKind = (typeof GALLERY_KINDS)[number];

// Compile-time check: every ``AssetKind`` other than the explicit
// non-gallery exception must appear in ``GALLERY_KINDS`` above. If a
// new AssetKind is added without an entry here, ``Missing`` resolves
// to that literal (or to the explicit exception, which is fine), and
// the assertion forces the contributor to either add it as gallery-
// visible or document it as a new exception.
type Missing = Exclude<
  AssetKind,
  | GalleryKind
  | "ontology_workspace"
  | "ontology_studio"
  | "connector"
  | "network_mapping"
  | "ontology_operation"
  | "tabular_ontology_mapping"
>;
const _Exhaustive: [Missing] extends [never] ? true : false = true;
void _Exhaustive;

describe("project Library asset kinds", () => {
  it("contains every Library-visible AssetKind", () => {
    // Runtime mirror of the compile-time exhaustiveness check above.
    // The compile-time check guards the type union; this runtime
    // assertion guards the value array. Together they catch a kind
    // landing in ``AssetKind`` *and* in ``GALLERY_KINDS`` but not
    // being mirrored into ``ASSET_KINDS_ALLOWLIST``.
    const allowlist = new Set<string>(ASSET_KINDS_ALLOWLIST);
    const missing = GALLERY_KINDS.filter((k) => !allowlist.has(k));
    expect(missing).toEqual([]);
  });

  it("does not expose internal or retired AssetKinds", () => {
    const known = new Set<string>(GALLERY_KINDS);
    const stray = ASSET_KINDS_ALLOWLIST.filter((k) => !known.has(k));
    expect(stray).toEqual([]);
  });
});
