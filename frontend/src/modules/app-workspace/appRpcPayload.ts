function binaryBytes(value: unknown, seen: Set<unknown>): number {
  if (value instanceof ArrayBuffer) return value.byteLength;
  if (ArrayBuffer.isView(value)) return value.byteLength;
  if (!value || typeof value !== "object" || seen.has(value)) return 0;
  seen.add(value);
  if (Array.isArray(value)) {
    return value.reduce((total, item) => total + binaryBytes(item, seen), 0);
  }
  return Object.values(value).reduce(
    (total, item) => total + binaryBytes(item, seen),
    0,
  );
}

/** `json` as UTF-8, in a buffer of exactly that length so `postMessage` can
 *  transfer it. */
export function appRpcEncodeText(json: string): ArrayBuffer {
  const encoded = new TextEncoder().encode(json);
  // A transfer hands the whole ArrayBuffer over, so return one that holds
  // nothing but these bytes rather than whatever TextEncoder allocated.
  return encoded.buffer.byteLength === encoded.byteLength
    ? (encoded.buffer as ArrayBuffer)
    : (encoded.slice().buffer as ArrayBuffer);
}

export function appRpcPayloadSize(value: unknown): number {
  const jsonBytes = new TextEncoder().encode(JSON.stringify(value)).byteLength;
  return jsonBytes + binaryBytes(value, new Set());
}

export function appRpcTransferables(value: unknown): Transferable[] {
  const buffers = new Set<ArrayBuffer>();
  const visit = (candidate: unknown): void => {
    if (candidate instanceof ArrayBuffer) {
      buffers.add(candidate);
      return;
    }
    if (ArrayBuffer.isView(candidate)) {
      buffers.add(candidate.buffer as ArrayBuffer);
      return;
    }
    if (!candidate || typeof candidate !== "object") return;
    if (Array.isArray(candidate)) {
      candidate.forEach(visit);
      return;
    }
    Object.values(candidate).forEach(visit);
  };
  visit(value);
  return [...buffers];
}
