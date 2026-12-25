import { defineSourceText } from "@/lib/i18n";
import { isRecord, stringValue } from "./mappingConfigValues";

/**
 * Identifier claims and the rest of a mapping's ``identity_resolution`` block.
 *
 * Mirrors ``compile_tabular_source_identity_contract`` and
 * ``compile_tabular_identifier_claim_specs`` in
 * ``backend/modules/ontology/identity_resolution/source_contracts`` and
 * ``backend/modules/ontology/tabular_mapping/identifiers/claims.py``. A claim
 * says that a column holds a registered identifier (for example
 * ``court_metrics_team_id``), which resolution uses to join records across
 * tables and projects.
 */

// Mirrors IDENTIFIER_ROLES in identity_resolution/types_constants.py.
export const IDENTIFIER_ROLES = [
  "entity_unique",
  "composite_component",
  "grouping_key",
  "weak_signal",
  "forbidden_for_auto_merge",
] as const;

/** The backend reads a claim with no role as a composite component. */
export const DEFAULT_IDENTIFIER_ROLE = "composite_component";

/** Mirrors IDENTIFIER_CONFLICT_SCOPES. */
export const IDENTIFIER_CONFLICT_SCOPE_SOURCE_ASSET = "source_asset";

export interface IdentifierClaimDraft {
  namespace: string;
  column: string;
  /** Null keeps the backend default, a composite component. */
  role: string | null;
  /** Null keeps the backend default of 1. */
  confidence: number | null;
  conflict_scope: string | null;
  /** Null keeps the backend default, which uses the claim in the composite key. */
  use_as_composite_component: boolean | null;
}

export interface IdentityResolutionDraft {
  identifier_claims: IdentifierClaimDraft[];
  /**
   * Every other ``identity_resolution`` key exactly as stored (strategy,
   * enabled, composite_keys, activation_gates, default_scope, and the rest).
   * Null when the mapping had no ``identity_resolution`` block at all, which
   * the backend treats differently from an empty one: with no block it infers
   * claims from identity columns.
   */
  identity_resolution: Record<string, unknown> | null;
  /**
   * When true, the identity is unique across every table in the project, so the
   * same key loaded from different tables resolves to one entity. When false
   * (default) the identity is scoped per source table.
   */
  identity_global: boolean;
}

export function blankIdentifierClaim(column = ""): IdentifierClaimDraft {
  return {
    namespace: "",
    column,
    role: "entity_unique",
    confidence: null,
    conflict_scope: null,
    use_as_composite_component: null,
  };
}

export function identityResolutionFromConfig(
  value: unknown,
): IdentityResolutionDraft {
  if (!isRecord(value)) {
    return {
      identifier_claims: [],
      identity_resolution: null,
      identity_global: false,
    };
  }
  const { identifier_claims: rawClaims, ...rest } = value;
  return {
    identifier_claims: Array.isArray(rawClaims)
      ? rawClaims.filter(isRecord).map(identifierClaimFromConfig)
      : [],
    identity_resolution: rest,
    identity_global: rest.default_scope === "project",
  };
}

function identifierClaimFromConfig(
  item: Record<string, unknown>,
): IdentifierClaimDraft {
  return {
    namespace: stringValue(item.namespace) ?? "",
    // ``source_column`` is the backend's accepted alias for ``column``.
    column: stringValue(item.column) ?? stringValue(item.source_column) ?? "",
    role: stringValue(item.role),
    confidence: confidenceValue(item.confidence),
    conflict_scope: stringValue(item.conflict_scope),
    use_as_composite_component:
      typeof item.use_as_composite_component === "boolean"
        ? item.use_as_composite_component
        : null,
  };
}

/**
 * The ``identity_resolution`` value to save, or undefined to omit the key.
 *
 * A mapping that gains its first claim here also gets
 * ``composite_from_identity_columns``: an explicit block switches off the
 * backend's inferred defaults, and this keeps the same-table key the mapping
 * already had from its identity columns.
 */
export function identityResolutionToConfig(
  draft: IdentityResolutionDraft & { identity_columns: string[] },
): Record<string, unknown> | undefined {
  const claims = draft.identifier_claims
    .filter((claim) => claim.namespace.trim() || claim.column)
    .map(identifierClaimToConfig);
  const global = draft.identity_global && draft.identity_columns.length > 0;
  if (draft.identity_resolution === null && claims.length === 0 && !global) {
    return undefined;
  }
  const resolution: Record<string, unknown> = {
    ...(draft.identity_resolution ?? { composite_from_identity_columns: true }),
  };
  if (claims.length > 0) {
    resolution.identifier_claims = claims;
  }
  if (global) {
    // Project-scope the identity so the same key across tables is one entity.
    resolution.composite_from_identity_columns = true;
    resolution.default_scope = "project";
  } else if (resolution.default_scope === "project") {
    delete resolution.default_scope;
  }
  return resolution;
}

function identifierClaimToConfig(
  claim: IdentifierClaimDraft,
): Record<string, unknown> {
  const out: Record<string, unknown> = {
    namespace: normalizeNamespaceName(claim.namespace),
    column: claim.column,
  };
  if (claim.role) out.role = claim.role;
  if (claim.confidence !== null) out.confidence = claim.confidence;
  if (claim.conflict_scope) out.conflict_scope = claim.conflict_scope;
  if (claim.use_as_composite_component !== null) {
    out.use_as_composite_component = claim.use_as_composite_component;
  }
  return out;
}

/** Mirrors ``normalize_namespace_name`` without the default alias table. */
export function normalizeNamespaceName(value: string): string {
  return value
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

export interface IdentifierClaimIssue {
  index: number;
  message: string;
}

/**
 * Problems the backend would reject on save, phrased for the operator.
 * ``claimableColumns`` are the identity columns plus mapped property columns,
 * the only columns the backend lets a claim read.
 */
export function identifierClaimIssues(
  claims: IdentifierClaimDraft[],
  claimableColumns: string[],
): IdentifierClaimIssue[] {
  const issues: IdentifierClaimIssue[] = [];
  const roleByNamespace = new Map<string, string>();
  claims.forEach((claim, index) => {
    const row = index + 1;
    const namespace = normalizeNamespaceName(claim.namespace);
    if (!namespace) {
      issues.push({
        index,
        message: defineSourceText("ID {row} needs an ID type.", { row }),
      });
    } else if (namespace.length > 80) {
      issues.push({
        index,
        message: defineSourceText(
          "ID {row} type name must be 80 characters or fewer.",
          { row },
        ),
      });
    }
    if (!claim.column) {
      issues.push({
        index,
        message: defineSourceText("ID {row} needs a column.", { row }),
      });
    } else if (!claimableColumns.includes(claim.column)) {
      issues.push({
        index,
        message: defineSourceText(
          "ID {row} reads {column}. Pick it as an identity column or map it as a property first.",
          { row, column: claim.column },
        ),
      });
    }
    if (
      claim.role !== null &&
      !(IDENTIFIER_ROLES as readonly string[]).includes(claim.role)
    ) {
      issues.push({
        index,
        message: defineSourceText("ID {row} has an unknown role.", {
          row,
        }),
      });
    }
    if (
      claim.confidence !== null &&
      !(claim.confidence >= 0 && claim.confidence <= 1)
    ) {
      issues.push({
        index,
        message: defineSourceText(
          "ID {row} confidence must be between 0 and 1.",
          { row },
        ),
      });
    }
    const role = claim.role ?? DEFAULT_IDENTIFIER_ROLE;
    const earlierRole = namespace ? roleByNamespace.get(namespace) : undefined;
    if (earlierRole !== undefined && earlierRole !== role) {
      issues.push({
        index,
        message: defineSourceText(
          "ID {row} gives {namespace} a different role than an earlier row. Use one role per ID type.",
          { row, namespace },
        ),
      });
    } else if (namespace) {
      roleByNamespace.set(namespace, role);
    }
  });
  return issues;
}

function confidenceValue(value: unknown): number | null {
  if (typeof value === "number") return value;
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}
