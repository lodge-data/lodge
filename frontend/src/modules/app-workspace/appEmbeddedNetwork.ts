export interface AppEmbeddedNetworkRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export type EmbeddedNetworkCommand = (
  command: Record<string, unknown>,
) => Promise<unknown> | unknown;

export interface AppEmbeddedNetworkView {
  id: string;
  rect: AppEmbeddedNetworkRect;
  initialData: Record<string, unknown>;
}

export interface AppEmbeddedNetworkHost {
  mount: (view: AppEmbeddedNetworkView) => void;
  layout: (id: string, rect: AppEmbeddedNetworkRect) => void;
  configure: (id: string, initialData: Record<string, unknown>) => void;
  command: (id: string, command: Record<string, unknown>) => Promise<unknown>;
  unmount: (id: string) => void;
}

export const APP_NETWORK_EMBED_RPC_UNHANDLED = Symbol(
  "app-network-embed-rpc-unhandled",
);

const MAX_NETWORK_EMBED_PAYLOAD_BYTES = 256 * 1024;
const MAX_NETWORK_EMBED_DIMENSION = 8_192;

class AppNetworkEmbedRequestError extends Error {}

function argsObject(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new AppNetworkEmbedRequestError(
      "Embedded network request must be an object.",
    );
  }
  return value as Record<string, unknown>;
}

function embedId(value: unknown): string {
  if (typeof value !== "string" || !/^[a-zA-Z0-9:_-]{1,128}$/.test(value)) {
    throw new AppNetworkEmbedRequestError(
      "Embedded network id must contain 1-128 letters, numbers, colons, underscores, or hyphens.",
    );
  }
  return value;
}

function viewObject(value: unknown): Record<string, unknown> {
  if (value == null) return {};
  if (typeof value !== "object" || Array.isArray(value)) {
    throw new AppNetworkEmbedRequestError(
      "Embedded network initialView must be an object.",
    );
  }
  let encoded: string;
  try {
    encoded = JSON.stringify(value);
  } catch {
    throw new AppNetworkEmbedRequestError(
      "Embedded network data must be JSON-serializable.",
    );
  }
  if (
    new TextEncoder().encode(encoded).byteLength >
    MAX_NETWORK_EMBED_PAYLOAD_BYTES
  ) {
    throw new AppNetworkEmbedRequestError(
      `Embedded network data may not exceed ${MAX_NETWORK_EMBED_PAYLOAD_BYTES} bytes.`,
    );
  }
  return value as Record<string, unknown>;
}

function rectObject(value: unknown): AppEmbeddedNetworkRect {
  const rect = argsObject(value);
  const keys = ["x", "y", "width", "height"] as const;
  for (const key of keys) {
    const coordinate = rect[key];
    if (
      typeof coordinate !== "number" ||
      !Number.isFinite(coordinate) ||
      Math.abs(coordinate) > 100_000
    ) {
      throw new AppNetworkEmbedRequestError(
        `Embedded network rect ${key} must be a finite, bounded number.`,
      );
    }
  }
  const parsed = {
    x: rect.x as number,
    y: rect.y as number,
    width: rect.width as number,
    height: rect.height as number,
  };
  if (parsed.width <= 0 || parsed.height <= 0) {
    throw new AppNetworkEmbedRequestError(
      "Embedded network width and height must be positive.",
    );
  }
  if (
    parsed.width > MAX_NETWORK_EMBED_DIMENSION ||
    parsed.height > MAX_NETWORK_EMBED_DIMENSION
  ) {
    throw new AppNetworkEmbedRequestError(
      `Embedded network width and height may not exceed ${MAX_NETWORK_EMBED_DIMENSION}px.`,
    );
  }
  return parsed;
}

export async function dispatchAppNetworkEmbedRpc(
  method: string,
  rawArgs: unknown,
  host?: AppEmbeddedNetworkHost,
): Promise<unknown | typeof APP_NETWORK_EMBED_RPC_UNHANDLED> {
  if (!method.startsWith("networkEmbed")) {
    return APP_NETWORK_EMBED_RPC_UNHANDLED;
  }
  if (!host) {
    throw new AppNetworkEmbedRequestError(
      "Embedded network host is unavailable.",
    );
  }
  const args = argsObject(rawArgs);
  const id = embedId(args.id);
  switch (method) {
    case "networkEmbedMount":
      host.mount({
        id,
        rect: rectObject(args.rect),
        initialData: viewObject(args.initialView),
      });
      return { id };
    case "networkEmbedLayout":
      host.layout(id, rectObject(args.rect));
      return null;
    case "networkEmbedConfigure":
      host.configure(id, viewObject(args.initialView));
      return null;
    case "networkEmbedCommand":
      return host.command(id, viewObject(args.command));
    case "networkEmbedUnmount":
      host.unmount(id);
      return null;
    default:
      throw new AppNetworkEmbedRequestError(
        `Unsupported embedded network method: ${method}`,
      );
  }
}

export { AppNetworkEmbedRequestError };
