/** The rendered pot art and its frame sequences, the same files and measures as
 * the landing page's (landing/landing-brew.js). */
const DIR = "/welcome/clay/";
export const clay = (name: string) => `${DIR}${name}.webp`;

/** Fractions of the square pot picture, and crops of the 1200px frame squares. */
export const POT = {
  body: 0.86,
  bottom: 0.947,
  mouth: { x: 0.5, y: 0.3209, width: 0.5273 },
  frame: 1200,
  potion: { x: 250, y: 220, w: 700, h: 264 },
  splash: { x: 143, y: 81, w: 900, h: 504 },
} as const;

interface Crop {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** A rendered sequence, each frame fetched and decoded once into a cropped
 * bitmap so playing it never decodes. */
export class Frames {
  readonly bitmaps: (ImageBitmap | null)[];
  readonly count: number;
  private readonly prefix: string;
  private readonly crop: Crop;
  constructor(prefix: string, count: number, crop: Crop) {
    this.prefix = prefix;
    this.count = count;
    this.crop = crop;
    this.bitmaps = new Array<ImageBitmap | null>(count).fill(null);
  }

  async load(signal: AbortSignal) {
    const { x, y, w, h } = this.crop;
    await Promise.all(
      this.bitmaps.map(async (_, index) => {
        try {
          const response = await fetch(
            clay(`${this.prefix}-${String(index).padStart(2, "0")}`),
            { signal },
          );
          if (!response.ok) return;
          this.bitmaps[index] = await createImageBitmap(await response.blob(), x, y, w, h);
        } catch {
          // A missing frame leaves the one before it on screen.
        }
      }),
    );
  }

  close() {
    for (const bitmap of this.bitmaps) bitmap?.close();
    this.bitmaps.fill(null);
  }
}

/** Paints one sequence at a fractional position, neighbouring frames blended,
 * so 18 rendered frames a second still move at the screen's own rate. */
export function paintFrames(
  canvas: HTMLCanvasElement,
  frames: Frames,
  position: number,
  loop: boolean,
  gain = 1,
) {
  const context = canvas.getContext("2d");
  if (!context) return;
  const { width, height } = canvas;
  const at = Math.floor(position);
  const a = loop ? at % frames.count : at;
  const b = loop ? (a + 1) % frames.count : a + 1;
  if (a >= frames.count) {
    context.clearRect(0, 0, width, height);
    return;
  }
  const first = frames.bitmaps[a];
  if (!first) return;
  const second = b < frames.count ? frames.bitmaps[b] : null;
  const blend = second ? position - at : 0;
  context.globalCompositeOperation = "source-over";
  context.clearRect(0, 0, width, height);
  // Added light: the two weights sum to one, and a second pass brightens.
  context.globalCompositeOperation = "lighter";
  for (let pass = gain; pass > 0.004; pass -= 1) {
    const weight = Math.min(1, pass);
    context.globalAlpha = weight * (1 - blend);
    context.drawImage(first, 0, 0, width, height);
    if (second && blend > 0) {
      context.globalAlpha = weight * blend;
      context.drawImage(second, 0, 0, width, height);
    }
  }
  context.globalAlpha = 1;
}
