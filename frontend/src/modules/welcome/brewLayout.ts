/** Where cards sit around the pot. All in stage pixels. */
export interface Slot {
  x: number;
  y: number;
  width: number;
  tilt: number;
  /** Which row it is in, so a line between two cards knows which way to leave. */
  row: 0 | 1;
}

export interface Stage {
  width: number;
  height: number;
  /** Top of the liquid, and how wide the pot is. */
  mouthY: number;
  potWidth: number;
}

/** Card height over width, as in the card picture. */
export const CARD_RATIO = 1.4;
const GAP = 14;
const EDGE = 18;
/** Room over the top row for the lines that join it. */
const ABOVE = 46;
const PHONE = 520;
const WIDEST = 236;

export const cardsShown = (width: number) => (width < PHONE ? 6 : 9);

/** One row over the pot while it fits, then more on either side of the pot. */
export function objectSlots(count: number, stage: Stage): Slot[] {
  const { width, height, mouthY, potWidth } = stage;
  const phone = width < PHONE;
  const columns = phone ? Math.min(3, count) : count <= 4 ? count : count <= 6 ? 4 : 5;
  const top = Math.min(columns, count);
  const rest = count - top;
  const over = mouthY - ABOVE - 20;
  const fits = (width - EDGE * 2 - GAP * (columns - 1)) / Math.max(1, columns);
  const tall = phone
    ? (over - (rest ? GAP : 0)) / (rest ? 2 : 1)
    : rest
      ? (height - ABOVE - GAP * 2 - 8) / 2
      : over;
  const beside = Math.ceil(rest / 2);
  const flank =
    phone || !rest
      ? Infinity
      : ((width - potWidth * 1.04) / 2 - EDGE - GAP * (beside - 1)) / beside;
  const card = Math.floor(Math.max(72, Math.min(WIDEST, fits, tall / CARD_RATIO, flank)));
  const tallCard = card * CARD_RATIO;
  const middle = (top - 1) / 2;
  const slots: Slot[] = [];
  const spare = phone || rest ? 0 : Math.max(0, (over - tallCard) / 2);
  for (let i = 0; i < top; i += 1) {
    const from = i - middle;
    slots.push({
      x: width / 2 + from * (card + GAP),
      y: ABOVE + spare + tallCard / 2 + from * from * (phone ? 1 : 3),
      width: card,
      tilt: from * 1.1,
      row: 0,
    });
  }
  for (let i = 0; i < rest; i += 1) {
    if (phone) {
      slots.push({
        x: width / 2 + (i - (rest - 1) / 2) * (card + GAP),
        y: ABOVE + tallCard * 1.5 + GAP,
        width: card,
        tilt: 0,
        row: 1,
      });
      continue;
    }
    const left = i % 2 === 0;
    const step = Math.floor(i / 2) * (card + GAP) + EDGE + card / 2;
    slots.push({
      x: left ? step : width - step,
      y: height - 10 - tallCard / 2,
      width: card,
      tilt: left ? -1.4 : 1.4,
      row: 1,
    });
  }
  return slots;
}

/** The finished app in front, with the objects it was made from fanned behind. */
export function finishedSlots(count: number, stage: Stage): { app: Slot; objects: Slot[] } {
  const { width, height, mouthY } = stage;
  const phone = width < PHONE;
  const app = Math.min(phone ? 190 : 290, width * 0.46, (mouthY - 30) / CARD_RATIO / 1.12);
  const card = app * (phone ? 0.6 : 0.68);
  const middle = (count - 1) / 2;
  const appY = Math.min(mouthY - (app * CARD_RATIO) / 2 + 6, height - (app * CARD_RATIO) / 2);
  const reach = Math.max(0, width / 2 - EDGE - card / 2);
  const objects = Array.from({ length: count }, (_, i): Slot => {
    const from = middle ? (i - middle) / middle : 0;
    // Pushed out from the centre, so the middle cards still show beside the app.
    const side = Math.sign(from || (i % 2 ? 1 : -1)) * Math.pow(Math.abs(from), 0.62);
    return {
      x: width / 2 + side * reach,
      y: appY - app * 0.22 + from * from * app * 0.34,
      width: card,
      tilt: from * 9,
      row: 0,
    };
  });
  return { app: { x: width / 2, y: appY, width: app, tilt: 0, row: 1 }, objects };
}
