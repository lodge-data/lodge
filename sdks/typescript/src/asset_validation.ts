/** Argument checks shared by the asset and video read modules. */

const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export class AssetRequestError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "AssetRequestError";
  }
}

export function invalid(message: string): never {
  throw new AssetRequestError(message);
}

export function options(
  value: unknown,
  name: string,
  allowed: string[],
): Record<string, unknown> {
  if (value == null) return {};
  if (typeof value !== "object" || Array.isArray(value))
    invalid(`${name} options must be an object.`);
  const object = value as Record<string, unknown>;
  for (const key of Object.keys(object)) {
    if (!allowed.includes(key)) invalid(`Unknown ${name} option: ${key}`);
  }
  return object;
}

export function uuid(value: unknown, name: string): string {
  if (typeof value !== "string" || !UUID_PATTERN.test(value))
    invalid(`${name} must be a UUID.`);
  return value as string;
}

/** Check paging and fan-out limits before a request reaches the server. */
export function integer(
  value: unknown,
  name: string,
  fallback: number,
  minimum: number,
  maximum: number,
): number {
  if (value == null) return fallback;
  if (!Number.isInteger(value)) invalid(`${name} must be an integer.`);
  const number = value as number;
  if (number < minimum || number > maximum)
    invalid(`${name} must be between ${minimum} and ${maximum}.`);
  return number;
}
