import { readFileSync } from "node:fs";

export function readConfig(env = process.env) {
  return {
    serviceToken:
      env.REALTIME_SERVICE_TOKEN ||
      env.LODGE_REALTIME_SERVICE_TOKEN ||
      readToken(env.REALTIME_SERVICE_TOKEN_FILE),
    apiBaseUrl: trimTrailingSlash(
      env.REALTIME_API_BASE_URL || "http://api:8000",
    ),
    port: parsePort(env.REALTIME_PORT || "1234"),
    address: env.REALTIME_ADDRESS || "0.0.0.0",
    quiet: env.REALTIME_QUIET === "true",
  };
}

function readToken(path) {
  return path ? readFileSync(path, "utf8").trim() : "";
}

function trimTrailingSlash(value) {
  return value.replace(/\/+$/, "");
}

function parsePort(value) {
  const parsed = Number.parseInt(value, 10);
  if (!Number.isInteger(parsed) || parsed <= 0 || parsed > 65535) {
    throw new Error(`REALTIME_PORT must be a TCP port, got ${value}`);
  }
  return parsed;
}
