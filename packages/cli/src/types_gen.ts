/**
 * Strict TypeScript & Python type generation from a Lodge project's live
 * effective ontology and governed operation types.
 */

import { mkdirSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";

import type {
  EffectiveOntologyResponse,
  EffectiveProperty,
  EffectiveTypeRead,
  OperationTypeRead,
} from "./client.js";

function toPascalCase(raw: string): string {
  const cleaned = raw
    .replace(/[^a-zA-Z0-9]+/g, " ")
    .trim()
    .split(/\s+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join("");
  if (!cleaned) return "LodgeType";
  return /^[0-9]/.test(cleaned) ? `T${cleaned}` : cleaned;
}

function quoteKey(name: string): string {
  return /^[a-zA-Z_$][a-zA-Z0-9_$]*$/.test(name) ? name : JSON.stringify(name);
}

function propertyToTsType(prop: EffectiveProperty): string {
  const enumVals = prop.enum_values ?? prop.values;
  if (Array.isArray(enumVals) && enumVals.length > 0) {
    return enumVals.map((v) => JSON.stringify(v)).join(" | ");
  }
  const rawType = (prop.type ?? prop.data_type ?? "unknown").toLowerCase();
  switch (rawType) {
    case "string":
    case "text":
    case "str":
    case "uuid":
    case "date":
    case "datetime":
    case "timestamp":
    case "email":
    case "url":
    case "enum":
      return "string";
    case "integer":
    case "int":
    case "number":
    case "float":
    case "double":
    case "decimal":
    case "numeric":
    case "currency":
    case "percent":
      return "number";
    case "boolean":
    case "bool":
      return "boolean";
    case "array":
    case "list":
      return "unknown[]";
    case "object":
    case "json":
    case "jsonb":
    case "map":
    case "geometry":
    case "geo":
    case "point":
      return "Record<string, unknown>";
    default:
      return "unknown";
  }
}

function jsonSchemaToTsType(schema: unknown): string {
  if (!schema || typeof schema !== "object") return "unknown";
  const node = schema as Record<string, unknown>;
  if (Array.isArray(node.enum) && node.enum.length > 0) {
    return node.enum.map((v) => JSON.stringify(v)).join(" | ");
  }
  if (Array.isArray(node.anyOf) && node.anyOf.length > 0) {
    return node.anyOf.map(jsonSchemaToTsType).join(" | ");
  }
  if (Array.isArray(node.oneOf) && node.oneOf.length > 0) {
    return node.oneOf.map(jsonSchemaToTsType).join(" | ");
  }
  const t = node.type;
  if (Array.isArray(t)) {
    return t.map((item) => jsonSchemaToTsType({ ...node, type: item })).join(" | ");
  }
  switch (t) {
    case "string":
      return "string";
    case "integer":
    case "number":
      return "number";
    case "boolean":
      return "boolean";
    case "null":
      return "null";
    case "array":
      return `Array<${jsonSchemaToTsType(node.items)}>`;
    case "object": {
      const props = node.properties as Record<string, unknown> | undefined;
      if (!props || typeof props !== "object" || Object.keys(props).length === 0) {
        return "Record<string, unknown>";
      }
      const required = new Set(
        Array.isArray(node.required) ? node.required.filter((x): x is string => typeof x === "string") : []
      );
      const fields = Object.entries(props)
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([k, v]) => `${quoteKey(k)}${required.has(k) ? "" : "?"}: ${jsonSchemaToTsType(v)};`);
      return `{ ${fields.join(" ")} }`;
    }
    default:
      return "unknown";
  }
}

function renderEntityInterface(et: EffectiveTypeRead): { ifaceName: string; code: string } {
  const ifaceName = `${toPascalCase(et.name)}Properties`;
  const lines: string[] = [];
  if (et.display_name || et.deprecated) {
    lines.push(
      `/** ${et.display_name || et.name}${et.deprecated ? " (deprecated)" : ""} — source: ${et.source} */`
    );
  }
  lines.push(`export interface ${ifaceName} {`);
  const sortedProps = [...(et.properties ?? [])].sort((a, b) => a.name.localeCompare(b.name));
  for (const prop of sortedProps) {
    const optional = prop.required === true ? "" : "?";
    const tsType = propertyToTsType(prop);
    const nullSuffix = prop.nullable === false ? "" : " | null";
    const commentParts: string[] = [];
    if (prop.display_name && prop.display_name !== prop.name) commentParts.push(prop.display_name);
    if (prop.is_timeseries || prop.timeseries) commentParts.push("timeseries");
    if (prop.description) commentParts.push(prop.description.replace(/\*\//g, "* /"));
    if (commentParts.length > 0) {
      lines.push(`  /** ${commentParts.join(" — ")} */`);
    }
    lines.push(`  ${quoteKey(prop.name)}${optional}: ${tsType}${nullSuffix};`);
  }
  lines.push("}");
  return { ifaceName, code: lines.join("\n") };
}

function renderOperationInterface(op: OperationTypeRead): { ifaceName: string; code: string } {
  const ifaceName = `${toPascalCase(op.name)}Parameters`;
  const schema = op.parameter_schema ?? {};
  const props =
    schema && typeof schema === "object" && schema.properties && typeof schema.properties === "object"
      ? (schema.properties as Record<string, unknown>)
      : {};
  const required = new Set(
    Array.isArray(schema.required)
      ? schema.required.filter((x): x is string => typeof x === "string")
      : []
  );

  const lines: string[] = [];
  const docBits = [op.display_name || op.name, `target: ${op.target_entity_type}`];
  if (op.resulting_state) docBits.push(`-> ${op.resulting_state}`);
  lines.push(`/** ${docBits.join(" | ")} */`);
  lines.push(`export interface ${ifaceName} {`);
  for (const [key, propSchema] of Object.entries(props).sort(([a], [b]) => a.localeCompare(b))) {
    lines.push(`  ${quoteKey(key)}${required.has(key) ? "" : "?"}: ${jsonSchemaToTsType(propSchema)};`);
  }
  lines.push("}");
  return { ifaceName, code: lines.join("\n") };
}

export function generateTypeScriptTypes(
  ontology: EffectiveOntologyResponse,
  operations: OperationTypeRead[],
  meta: { branchId?: string | null; branchName?: string | null } = {}
): string {
  const activeEntities = [...ontology.entity_types]
    .filter((et) => !et.deprecated)
    .sort((a, b) => a.name.localeCompare(b.name));
  const activeRels = [...ontology.relationship_types]
    .filter((rt) => !rt.deprecated)
    .sort((a, b) => a.name.localeCompare(b.name));
  const activeOps = [...operations]
    .filter((op) => !op.archived_at)
    .sort((a, b) => a.name.localeCompare(b.name));

  const lines: string[] = [
    "/*",
    " * Generated by @lodge-labs/cli (`lodge types`). Do not edit manually.",
    ` * Project: ${ontology.project_id}`,
    ` * Branch: ${meta.branchName ?? meta.branchId ?? "Main"}`,
    " * Re-run `lodge types` whenever the ontology or governed operations change.",
    " */",
    "",
  ];

  const entityMapEntries: string[] = [];
  for (const et of activeEntities) {
    const { ifaceName, code } = renderEntityInterface(et);
    lines.push(code, "");
    entityMapEntries.push(`  ${JSON.stringify(et.name)}: ${ifaceName};`);
  }

  lines.push("export interface LodgeEntityPropertiesMap {");
  lines.push(...entityMapEntries);
  lines.push("}");
  lines.push("");
  lines.push(
    activeEntities.length > 0
      ? "export type LodgeEntityTypeName = keyof LodgeEntityPropertiesMap;"
      : "export type LodgeEntityTypeName = never;"
  );
  lines.push("");

  const relNames = activeRels.map((rt) => JSON.stringify(rt.name));
  lines.push(
    relNames.length > 0
      ? `export type LodgeRelationshipTypeName =\n  | ${relNames.join("\n  | ")};`
      : "export type LodgeRelationshipTypeName = never;"
  );
  lines.push("");

  const opParamEntries: string[] = [];
  const opMetaEntries: string[] = [];
  for (const op of activeOps) {
    const { ifaceName, code } = renderOperationInterface(op);
    lines.push(code, "");
    opParamEntries.push(`  ${JSON.stringify(op.name)}: ${ifaceName};`);
    const states = (op.allowed_source_states ?? []).map((s) => JSON.stringify(s)).join(", ");
    opMetaEntries.push(
      `  ${JSON.stringify(op.name)}: { targetEntityType: ${JSON.stringify(op.target_entity_type)}; allowedSourceStates: [${states}]; resultingState: ${op.resulting_state ? JSON.stringify(op.resulting_state) : "null"} };`
    );
  }

  lines.push("export interface LodgeOperationParametersMap {");
  lines.push(...opParamEntries);
  lines.push("}");
  lines.push("");
  lines.push("export interface LodgeOperationMetadataMap {");
  lines.push(...opMetaEntries);
  lines.push("}");
  lines.push("");
  lines.push(
    activeOps.length > 0
      ? "export type LodgeOperationName = keyof LodgeOperationParametersMap;"
      : "export type LodgeOperationName = never;"
  );
  lines.push("");
  lines.push(
    "export interface TypedLodgeEntity<T extends LodgeEntityTypeName = LodgeEntityTypeName> {",
    "  id: string;",
    "  entity_type: T;",
    "  display_name?: string | null;",
    "  operational_state?: string | null;",
    "  properties: LodgeEntityPropertiesMap[T];",
    "}"
  );
  lines.push("");
  return lines.join("\n");
}

function propertyToPyType(prop: EffectiveProperty): string {
  const enumVals = prop.enum_values ?? prop.values;
  if (Array.isArray(enumVals) && enumVals.length > 0) {
    return `Literal[${enumVals.map((v) => JSON.stringify(v)).join(", ")}]`;
  }
  const rawType = (prop.type ?? prop.data_type ?? "unknown").toLowerCase();
  switch (rawType) {
    case "string":
    case "text":
    case "str":
    case "uuid":
    case "date":
    case "datetime":
    case "timestamp":
    case "email":
    case "url":
    case "enum":
      return "str";
    case "integer":
    case "int":
      return "int";
    case "number":
    case "float":
    case "double":
    case "decimal":
    case "numeric":
    case "currency":
    case "percent":
      return "float";
    case "boolean":
    case "bool":
      return "bool";
    case "array":
    case "list":
      return "list[Any]";
    case "object":
    case "json":
    case "jsonb":
    case "map":
    case "geometry":
      return "dict[str, Any]";
    default:
      return "Any";
  }
}

export function generatePythonTypes(
  ontology: EffectiveOntologyResponse,
  operations: OperationTypeRead[],
  meta: { branchId?: string | null; branchName?: string | null } = {}
): string {
  const activeEntities = [...ontology.entity_types]
    .filter((et) => !et.deprecated)
    .sort((a, b) => a.name.localeCompare(b.name));
  const activeRels = [...ontology.relationship_types]
    .filter((rt) => !rt.deprecated)
    .sort((a, b) => a.name.localeCompare(b.name));
  const activeOps = [...operations]
    .filter((op) => !op.archived_at)
    .sort((a, b) => a.name.localeCompare(b.name));

  const lines: string[] = [
    '"""Generated by @lodge-labs/cli (`lodge types --lang python`). Do not edit manually.',
    "",
    `Project: ${ontology.project_id}`,
    `Branch: ${meta.branchName ?? meta.branchId ?? "Main"}`,
    '"""',
    "",
    "from __future__ import annotations",
    "",
    "from typing import Any, Literal, Optional, TypedDict",
    "",
  ];

  for (const et of activeEntities) {
    const className = `${toPascalCase(et.name)}Properties`;
    lines.push(`class ${className}(TypedDict, total=False):`);
    const props = [...(et.properties ?? [])].sort((a, b) => a.name.localeCompare(b.name));
    if (props.length === 0) {
      lines.push("    pass");
    } else {
      for (const prop of props) {
        const pyName = /^[a-zA-Z_][a-zA-Z0-9_]*$/.test(prop.name) ? prop.name : null;
        if (!pyName) continue;
        lines.push(`    ${pyName}: Optional[${propertyToPyType(prop)}]`);
      }
    }
    lines.push("");
  }

  const entLiteral = activeEntities.map((e) => JSON.stringify(e.name)).join(", ");
  const relLiteral = activeRels.map((r) => JSON.stringify(r.name)).join(", ");
  const opLiteral = activeOps.map((o) => JSON.stringify(o.name)).join(", ");

  lines.push(`EntityTypeName = ${entLiteral ? `Literal[${entLiteral}]` : "str"}`);
  lines.push(`RelationshipTypeName = ${relLiteral ? `Literal[${relLiteral}]` : "str"}`);
  lines.push(`OperationName = ${opLiteral ? `Literal[${opLiteral}]` : "str"}`);
  lines.push("");
  return lines.join("\n");
}

export function writeGeneratedTypesFile(outPath: string, content: string): void {
  mkdirSync(dirname(outPath), { recursive: true });
  writeFileSync(outPath, content, "utf8");
}
