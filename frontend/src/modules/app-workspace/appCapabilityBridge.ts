import { ApiRequestError, apiFetch } from "@/api/client";

const CAPABILITY_NAME = /^[a-z][a-z0-9_]{0,127}$/;

type JsonObject = Record<string, unknown>;

export const APP_CAPABILITY_RPC_UNHANDLED = Symbol(
  "app-capability-rpc-unhandled",
);

export class AppCapabilityRequestError extends Error {}

function invalid(message: string): never {
  throw new AppCapabilityRequestError(message);
}

function objectArgs(value: unknown): JsonObject {
  if (value == null) return {};
  if (typeof value !== "object" || Array.isArray(value)) {
    invalid("SDK options must be an object.");
  }
  return value as JsonObject;
}

function knownOptions(
  args: JsonObject,
  method: string,
  allowed: readonly string[],
): void {
  const known = new Set(allowed);
  for (const key of Object.keys(args)) {
    if (!known.has(key)) invalid(`Unknown ${method} option: ${key}`);
  }
}

function capabilityName(value: unknown): string {
  if (typeof value !== "string" || !CAPABILITY_NAME.test(value)) {
    invalid("Capability name is not valid.");
  }
  return value;
}

export async function dispatchAppCapabilityRpc(
  projectId: string,
  method: string,
  rawArgs: unknown,
  signal: AbortSignal,
): Promise<unknown | typeof APP_CAPABILITY_RPC_UNHANDLED> {
  if (!new Set(["capabilities", "describe", "call"]).has(method)) {
    return APP_CAPABILITY_RPC_UNHANDLED;
  }
  const args = objectArgs(rawArgs);
  let body: JsonObject;
  if (method === "capabilities") {
    knownOptions(args, method, []);
    body = { action: "capabilities" };
  } else if (method === "describe") {
    knownOptions(args, method, ["name"]);
    body = { action: "describe", name: capabilityName(args.name) };
  } else {
    knownOptions(args, method, ["name", "arguments"]);
    body = {
      action: "call",
      name: capabilityName(args.name),
      arguments: objectArgs(args.arguments),
    };
  }
  const params = new URLSearchParams({ project_id: projectId });
  try {
    return await apiFetch(`/app-workspaces/capabilities?${params}`, {
      method: "POST",
      body: JSON.stringify(body),
      signal,
    });
  } catch (error) {
    if (error instanceof ApiRequestError) {
      throw new AppCapabilityRequestError(
        error.detail || error.message || "Capability request failed.",
      );
    }
    throw error;
  }
}
