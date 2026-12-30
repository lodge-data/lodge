/**
 * A picture of an embedded map or network, for the agent that built the app.
 *
 * The pane is a frame of its own, so the app's screenshot has a hole where it
 * sits, and an agent that could not see a map asked a person whether it had
 * markers. The pane's frame draws the picture itself and hands it to the host.
 */

const MAX_PICTURE_WIDTH = 1_000;
export const MAX_PANE_PICTURE_CHARS = 400_000;
export const MAX_PANE_TEXT_CHARS = 1_000;

export interface AppNetworkPanePicture {
  /** A JPEG data URL, or null when the pane has drawn nothing yet. */
  picture: string | null;
  /** The words over the drawing: its legend, counts and empty messages. */
  text: string;
}

/** Keep every WebGL drawing readable after it is shown. Browsers otherwise
 *  clear it, and a later copy of the map comes out blank. Call before the
 *  pane renders. */
export function keepDrawingsReadable(): void {
  const original = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function (
    this: HTMLCanvasElement,
    kind: string,
    options?: Record<string, unknown>,
  ) {
    return original.call(
      this,
      kind as "webgl2",
      kind.includes("webgl")
        ? { ...options, preserveDrawingBuffer: true }
        : options,
    );
  } as typeof original;
}

export function pictureOfPane(): AppNetworkPanePicture {
  const text = (document.body.innerText || "").slice(0, MAX_PANE_TEXT_CHARS);
  const drawings = Array.from(document.querySelectorAll("canvas"))
    .map((canvas) => ({ canvas, box: canvas.getBoundingClientRect() }))
    .filter(({ canvas, box }) => canvas.width > 0 && box.width > 0 && box.height > 0);
  if (drawings.length === 0) return { picture: null, text };
  const scale = Math.min(1, MAX_PICTURE_WIDTH / window.innerWidth);
  const sheet = document.createElement("canvas");
  sheet.width = Math.round(window.innerWidth * scale);
  sheet.height = Math.round(window.innerHeight * scale);
  const context = sheet.getContext("2d");
  if (!context) return { picture: null, text };
  context.fillStyle = getComputedStyle(document.body).backgroundColor;
  context.fillRect(0, 0, sheet.width, sheet.height);
  for (const { canvas, box } of drawings) {
    context.drawImage(
      canvas,
      box.left * scale,
      box.top * scale,
      box.width * scale,
      box.height * scale,
    );
  }
  for (const quality of [0.8, 0.5]) {
    const picture = sheet.toDataURL("image/jpeg", quality);
    if (picture.length <= MAX_PANE_PICTURE_CHARS) return { picture, text };
  }
  return { picture: null, text };
}

/** What the frame sent, re-checked on arrival. */
export function parsePanePicture(value: unknown): AppNetworkPanePicture {
  const source = (value ?? {}) as Record<string, unknown>;
  return {
    picture:
      typeof source.picture === "string" &&
      source.picture.startsWith("data:image/jpeg;base64,") &&
      source.picture.length <= MAX_PANE_PICTURE_CHARS
        ? source.picture
        : null,
    text:
      typeof source.text === "string"
        ? source.text.slice(0, MAX_PANE_TEXT_CHARS)
        : "",
  };
}
