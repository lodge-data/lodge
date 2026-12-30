import {
  cardsShown,
  CARD_RATIO,
  finishedSlots,
  objectSlots,
  type Slot,
  type Stage,
} from "./brewLayout";
import { Particles } from "./brewParticles";
import { clay, Frames, paintFrames, POT } from "./potion";

/** What a tile is doing: circling the pot, held over it, or thrown in. */
export type TileRole = "orbit" | "hold" | "pour" | "gone";

export interface SceneState {
  /** ``inside`` tiles went in before this page opened, so they are not thrown again. */
  tiles: { id: string; role: TileRole; inside?: boolean }[];
  /** Object cards in the order they were made. The app's card is ``app``. */
  cards: string[];
  app: string | null;
  links: { id: string; from: string; to: string }[];
  /** The AI is at work: the liquid boils and the pot hops. */
  working: boolean;
  /** The tile or card the person is pointing at, here or in the text. */
  focus: string | null;
  /** Room kept clear at the top for something else, in pixels. */
  above: number;
  /** Pot size for this step, 1 being the first page's. */
  pot: number;
}

export interface SceneParts {
  stage: HTMLElement;
  back: HTMLElement;
  front: HTMLElement;
  shadow: HTMLElement;
  pool: HTMLElement;
  raysA: HTMLElement;
  raysB: HTMLElement;
  haze: HTMLElement;
  burst: HTMLElement;
  potion: HTMLCanvasElement;
  splash: HTMLCanvasElement;
  threads: HTMLCanvasElement;
  sparks: HTMLCanvasElement;
}

interface Pose {
  x: number;
  y: number;
  s: number;
  r: number;
  o: number;
}
interface Tile {
  role: TileRole;
  pose: Pose;
  speed: Pose;
  /** Seconds into the throw, below zero while it waits its turn. */
  t: number;
  from: Pose;
  splashed: boolean;
}
interface Card {
  pose: Pose & { rx: number; ry: number };
  speed: Pose;
  /** Seconds since it left the pot; null while it waits inside. */
  t: number | null;
  slot: Slot | null;
}

const THROW = 0.95;
const HELD = 1.15;
const OUT = 1.05;
const DRAW = 0.9;
const BETWEEN_CARDS = 0.42;
const HOP_EVERY = 3.8;

const clamp = (value: number, low = 0, high = 1) => Math.min(high, Math.max(low, value));
const mix = (a: number, b: number, k: number) => a + (b - a) * k;
const easeOut = (k: number) => 1 - (1 - k) ** 3;
const easeIn = (k: number) => k ** 3;
const over = (k: number) => 1 + 2.6 * (k - 1) ** 3 + 1.6 * (k - 1) ** 2;
const elastic = (k: number) =>
  k <= 0 ? 0 : k >= 1 ? 1 : 2 ** (-9 * k) * Math.sin(((k * 10 - 0.75) * 2 * Math.PI) / 3) + 1;
const still = (): Pose => ({ x: 0, y: 0, s: 0, r: 0, o: 0 });

/** Moves a pose toward a target like a spring that settles with one small
 * overshoot. */
function spring(pose: Pose, speed: Pose, target: Pose, dt: number, stiff = 90, damp = 15) {
  for (const key of ["x", "y", "s", "r", "o"] as const) {
    speed[key] += ((target[key] - pose[key]) * stiff - speed[key] * damp) * dt;
    pose[key] += speed[key] * dt;
  }
}

/** The landing page's pot, but nothing in it is on a loop: tiles go in when a
 * system or a file really arrives, and a card comes out for each object. */
export class BrewScene {
  private state: SceneState = {
    tiles: [], cards: [], app: null, links: [], working: false, focus: null, above: 0, pot: 1,
  };
  private readonly tiles = new Map<string, Tile>();
  private readonly cards = new Map<string, Card>();
  private readonly drawn = new Map<string, number>();
  private readonly nodes = new Map<string, HTMLElement>();
  private readonly particles: Particles;
  private readonly calm = new Frames("potion", 24, POT.potion);
  private readonly boil = new Frames("potion-boil", 24, POT.potion);
  private readonly crown = new Frames("splash", 16, POT.splash);
  private readonly aborter = new AbortController();
  private readonly calmMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  private stage: Stage = { width: 0, height: 0, mouthY: 0, potWidth: 0 };
  private box = 0;
  private potScale = 1;
  private clock = 0;
  private potionClock = 0;
  private splashAge = 9;
  private ripple = 0;
  private heat = 0;
  private hop = 9;
  private hopPower = 0;
  private pop = 9;
  private popPower = 0;
  private sinceCard = 9;
  private sinceHop = 0;
  private motes = 0;
  private frame = 0;
  private last = 0;
  private visible = true;
  private pointer = { x: 0, y: 0 };
  private tilt = { x: 0, y: 0 };

  private readonly parts: SceneParts;

  constructor(parts: SceneParts) {
    this.parts = parts;
    const sparkle = new Image();
    sparkle.src = clay("sparkle");
    this.particles = new Particles(sparkle);
    this.resize();
    const { signal } = this.aborter;
    void this.calm.load(signal).then(() => {
      if (this.calmMotion) this.settle();
      if (!signal.aborted) void this.crown.load(signal);
      if (!signal.aborted) void this.boil.load(signal);
    });
  }

  destroy() {
    this.aborter.abort();
    this.stop();
    for (const frames of [this.calm, this.boil, this.crown]) frames.close();
  }

  /** Lets the scene move an element React made. */
  attach(id: string, node: HTMLElement | null) {
    if (node) this.nodes.set(id, node);
    else this.nodes.delete(id);
  }

  start() {
    if (this.frame || this.calmMotion) return;
    this.last = performance.now();
    const tick = (now: number) => {
      const dt = clamp((now - this.last) / 1000, 0, 0.05);
      this.last = now;
      if (this.visible) this.render(dt);
      this.frame = requestAnimationFrame(tick);
    };
    this.frame = requestAnimationFrame(tick);
  }

  stop() {
    cancelAnimationFrame(this.frame);
    this.frame = 0;
  }

  setVisible(visible: boolean) {
    this.visible = visible;
  }

  set(state: SceneState) {
    const poured = state.tiles.filter(
      (tile) => tile.role === "pour" && this.tiles.get(tile.id)?.role !== "pour",
    );
    this.state = state;
    const ids = new Set(state.tiles.map((tile) => tile.id));
    for (const id of [...this.tiles.keys()]) if (!ids.has(id)) this.tiles.delete(id);
    state.tiles.forEach(({ id, role, inside }, index) => {
      const known = this.tiles.get(id);
      if (!known) {
        const side = index % 2 ? 1 : -1;
        const pose = {
          x: this.stage.width / 2 + side * this.stage.width * 0.75,
          y: this.stage.height * 0.2, s: 0.8, r: side * 140, o: 0,
        };
        this.tiles.set(id, {
          role, pose, speed: still(), from: { ...pose }, splashed: inside === true,
          t: -HELD - Math.max(0, poured.findIndex((tile) => tile.id === id)) * 0.7,
        });
        return;
      }
      if (known.role === role) return;
      if (role === "pour") {
        known.t = -0.18;
        known.splashed = false;
      } else if (known.role === "pour") {
        // Back out of the pot, as when the person goes back a step.
        known.pose = { x: this.stage.width / 2, y: this.stage.mouthY, s: 0.3, r: 0, o: 1 };
        known.speed = { ...still(), y: -900 };
        this.wave(0.7);
      }
      known.role = role;
    });
    const all = new Set(state.app ? [...state.cards, state.app] : state.cards);
    for (const id of [...this.cards.keys()]) if (!all.has(id)) this.cards.delete(id);
    for (const id of all) {
      if (this.cards.has(id)) continue;
      this.cards.set(id, { pose: { ...still(), rx: 0, ry: 180 }, speed: still(), t: null, slot: null });
    }
    this.place();
    if (this.calmMotion) this.settle();
  }

  /** The person typed: the liquid answers. */
  poke(power = 0.4) {
    this.wave(power);
  }

  /** The person pointed at or pressed the pot. */
  bump(power = 0.7) {
    this.jump(power);
    this.wave(power * 0.8);
  }

  point(x: number, y: number) {
    this.pointer = { x, y };
  }

  tiltCard(x: number, y: number) {
    this.tilt = { x, y };
  }

  resize() {
    const { stage, potion, splash, threads, sparks, back, front, shadow } = this.parts;
    const width = stage.clientWidth;
    const height = stage.clientHeight;
    if (!width || !height) return;
    const pot = Math.min(width * 0.4, height * 0.42, 340);
    this.box = pot / POT.body;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    for (const canvas of [threads, sparks]) {
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
    }
    for (const node of [back, front, shadow]) {
      Object.assign(node.style, { width: `${this.box}px`, height: `${this.box}px` });
    }
    for (const [canvas, crop] of [[potion, POT.potion], [splash, POT.splash]] as const) {
      const k = this.box / POT.frame;
      Object.assign(canvas.style, {
        left: `${crop.x * k}px`, top: `${crop.y * k}px`,
        width: `${crop.w * k}px`, height: `${crop.h * k}px`,
      });
      const density = Math.min(1, k * ratio * 1.1);
      canvas.width = Math.round(crop.w * density);
      canvas.height = Math.round(crop.h * density);
    }
    this.stage = { ...this.stage, width, height };
    this.measure();
    this.place();
    if (this.calmMotion) this.settle();
  }

  private measure() {
    const { width, height } = this.stage;
    const box = this.box * this.potScale;
    this.stage = {
      width,
      height,
      mouthY: height - 16 - box * (POT.bottom - POT.mouth.y),
      potWidth: box * POT.body,
    };
  }

  /** Where every card belongs now, from the pot's final size for this step. */
  private place() {
    const { cards, app, pot } = this.state;
    const box = this.box * pot;
    const stage = {
      ...this.stage,
      mouthY: this.stage.height - 16 - box * (POT.bottom - POT.mouth.y),
      potWidth: box * POT.body,
    };
    const shown = cards.slice(0, cardsShown(stage.width));
    const done = app ? finishedSlots(shown.length, stage) : null;
    const slots = done?.objects ?? objectSlots(shown.length, stage);
    shown.forEach((id, index) => this.slot(id, slots[index]));
    if (app && done) this.slot(app, done.app);
  }

  private slot(id: string, slot: Slot) {
    const card = this.cards.get(id);
    const node = this.nodes.get(id);
    if (card) {
      // The new width applies at once, so the scale takes up the difference.
      if (card.slot && card.t !== null) card.pose.s *= card.slot.width / slot.width;
      card.slot = slot;
    }
    if (!node) return;
    node.style.width = `${slot.width}px`;
    node.style.height = `${slot.width * CARD_RATIO}px`;
    node.style.fontSize = `${Math.max(9, slot.width / 14.5)}px`;
    node.dataset.small = String(slot.width < 132);
  }

  private wave(power: number) {
    this.ripple = Math.max(this.ripple, power);
    if (this.calmMotion) return;
    const { width, mouthY } = this.stage;
    this.particles.splash(width / 2, mouthY, Math.round(20 * power), 0.5 + power * 0.35);
    if (power > 0.5) this.splashAge = 0;
  }

  private jump(power: number) {
    if (this.hop < 0.5) return;
    this.hop = 0;
    this.hopPower = power;
  }

  private burst(power: number) {
    this.pop = 0;
    this.popPower = power;
    const { width, mouthY, potWidth } = this.stage;
    this.particles.splash(width / 2, mouthY, Math.round(14 + power * 46), 0.8 + power * 0.5);
    this.particles.sparkles(width / 2, mouthY - 30, potWidth * 0.9, Math.round(4 + power * 24), 120 + power * 110);
  }

  /** Everything where it ends up, for people who asked for less motion. */
  private settle() {
    this.potScale = this.state.pot;
    this.measure();
    this.splashAge = 9;
    for (const card of this.cards.values()) card.t = OUT;
    for (const link of this.state.links) this.drawn.set(link.id, 1);
    for (const tile of this.tiles.values()) if (tile.role === "pour") tile.splashed = true;
    this.render(0, true);
  }

  private render(dt: number, final = false) {
    this.clock += dt;
    this.potScale += (this.state.pot - this.potScale) * (1 - Math.exp(-dt * 4));
    this.measure();
    this.heat += ((this.state.working ? 1 : 0) - this.heat) * (1 - Math.exp(-dt * 1.6));
    this.ripple = Math.max(0, this.ripple - dt * 1.8);
    this.splashAge += dt;
    this.hop += dt;
    this.pop += dt;
    this.sinceCard += dt;
    this.sinceHop += dt;
    if (this.state.working && !this.state.app && this.sinceHop > HOP_EVERY) {
      this.sinceHop = 0;
      this.jump(0.75);
    }
    this.renderTiles(dt, final);
    this.renderCards(dt, final);
    this.renderPot(dt);
    this.renderThreads(dt);
    const context = this.clear(this.parts.sparks);
    if (context) {
      this.particles.step(dt);
      this.particles.draw(context, false);
    }
  }

  private clear(canvas: HTMLCanvasElement) {
    const context = canvas.getContext("2d");
    if (!context) return null;
    context.setTransform(1, 0, 0, 1, 0, 0);
    context.clearRect(0, 0, canvas.width, canvas.height);
    const ratio = canvas.width / this.stage.width;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    return context;
  }

  private renderPot(dt: number) {
    const { parts, stage, heat, clock } = this;
    const flare = this.pop < 0.9 ? (1 - this.pop / 0.9) ** 2 * this.popPower : 0;
    let lift = 0;
    let turn = Math.sin(clock * 40) * 0.35 * heat;
    let wide = 1;
    let tall = 1;
    const k = this.hop / 0.46;
    if (k < 1) {
      const power = this.hopPower;
      if (k < 0.22) {
        const q = Math.sin((k / 0.22) * (Math.PI / 2));
        tall -= 0.1 * power * q;
        wide += 0.06 * power * q;
      } else if (k < 0.72) {
        const q = Math.sin(((k - 0.22) / 0.5) * Math.PI);
        lift = 26 * power * q;
        tall += 0.07 * power * q;
        wide -= 0.04 * power * q;
      } else {
        const q = (k - 0.72) / 0.28;
        tall -= 0.07 * power * Math.sin(q * Math.PI);
        wide += 0.05 * power * Math.sin(q * Math.PI);
        turn += Math.sin(q * Math.PI * 3) * 3 * power * (1 - q);
      }
    }
    const settle = this.pop / 1.1;
    if (settle < 1) {
      const e = elastic(settle);
      tall *= mix(1 + 0.18 * this.popPower, 1, e);
      wide *= mix(1 - 0.1 * this.popPower, 1, e);
    }
    const left = stage.width / 2 - this.box / 2;
    const top = stage.height - 16 - this.box * POT.bottom;
    const place = (y: number, r: number, x: number, z: number) =>
      `translate(${left}px, ${top - y}px) rotate(${r.toFixed(3)}deg) scale(${(x * this.potScale).toFixed(4)}, ${(z * this.potScale).toFixed(4)})`;
    parts.back.style.transform = parts.front.style.transform = place(lift, turn, wide, tall);
    const air = Math.min(1, lift / 40);
    parts.shadow.style.transform = place(0, 0, wide * (1 - air * 0.18), 1 - air * 0.1);
    parts.shadow.style.opacity = (1 - air * 0.45).toFixed(3);

    const boiling = heat > 0.35 && this.boil.bitmaps[0] !== null;
    this.potionClock += dt * 18 * (0.65 + heat * 0.6 + this.ripple * 0.5);
    paintFrames(
      parts.potion, boiling ? this.boil : this.calm, this.potionClock, true,
      1 + heat * 0.22 + this.ripple * 0.3 + flare * 0.5,
    );
    paintFrames(parts.splash, this.crown, this.splashAge * 24, false);

    const x = stage.width / 2;
    const light = clamp(0.34 + heat * 0.32 + this.ripple * 0.2 + flare * 0.6);
    const reach = 0.72 + heat * 0.16 + this.ripple * 0.05 + flare * 0.25;
    const lean = this.pointer.x * 5;
    parts.raysA.style.opacity = light.toFixed(3);
    parts.raysB.style.opacity = (light * 0.8).toFixed(3);
    parts.raysA.style.transform = `translate(${x}px, ${stage.mouthY}px) rotate(${(Math.sin(clock * 0.23) * 5 + lean).toFixed(2)}deg) scale(${reach.toFixed(3)})`;
    parts.raysB.style.transform = `translate(${x}px, ${stage.mouthY}px) rotate(${(Math.sin(clock * 0.17 + 1.3) * -7 + lean).toFixed(2)}deg) scale(${reach.toFixed(3)}, ${(reach * 0.94).toFixed(3)})`;
    parts.haze.style.opacity = clamp(0.45 + heat * 0.35 + this.ripple * 0.3 + flare * 0.5).toFixed(3);
    parts.haze.style.transform = `translate(${x}px, ${stage.mouthY}px) scale(${(stage.potWidth / 300).toFixed(3)})`;
    parts.pool.style.opacity = clamp(0.6 + heat * 0.35 + flare * 0.4).toFixed(3);
    parts.pool.style.transform = `translate(${x}px, ${stage.height - 40}px)`;
    const shine = clamp(this.pop / 1.25);
    parts.burst.style.visibility = shine < 1 && this.popPower > 0 ? "visible" : "hidden";
    if (shine < 1) {
      parts.burst.style.opacity = ((1 - shine) ** 1.6 * Math.min(1, this.popPower + 0.2)).toFixed(3);
      parts.burst.style.transform = `translate(${x}px, ${stage.mouthY - 40}px) scale(${((0.3 + easeOut(shine) * 1.1) * (0.45 + this.popPower * 0.6)).toFixed(3)}) rotate(${(shine * 40).toFixed(1)}deg)`;
    }
    this.motes += dt * (2.4 + heat * 4 + this.ripple * 6);
    while (this.motes > 1) {
      this.motes -= 1;
      this.particles.mote(x, stage.mouthY, stage.potWidth * 0.6);
    }
  }

  private renderTiles(dt: number, final: boolean) {
    const { width, mouthY } = this.stage;
    const { above, focus } = this.state;
    const middle = width / 2;
    const ring = this.state.tiles.filter((tile) => tile.role === "orbit");
    const rx = Math.min(width * 0.37, 330);
    const room = mouthY - above;
    const heldY = above + room * 0.52;
    const busy = ring.some((tile) => tile.id === focus);
    for (const { id, role } of this.state.tiles) {
      const tile = this.tiles.get(id);
      const node = this.nodes.get(id);
      if (!tile || !node) continue;
      let depth = 1;
      if (role === "pour") {
        this.pour(tile, dt, heldY);
      } else {
        const target: Pose = { x: middle, y: heldY, s: 1, r: 0, o: 1 };
        if (role === "orbit") {
          const at = ring.findIndex((item) => item.id === id);
          const angle = (at / ring.length) * Math.PI * 2 + this.clock * 0.26 + 0.5;
          depth = Math.sin(angle);
          const lifted = id === focus;
          target.x = middle + Math.cos(angle) * rx + this.pointer.x * (10 + depth * 12);
          target.y =
            above + room * 0.4 + depth * Math.min(74, room * 0.17) +
            Math.sin(this.clock * 1.3 + at) * 6 + this.pointer.y * 8;
          target.s = 0.8 + depth * 0.2;
          target.r = Math.cos(angle) * 9;
          target.o = busy && !lifted ? 0.4 : 0.9 + depth * 0.1;
          if (lifted) {
            target.x = middle;
            target.y = above + room * 0.5;
            target.s = 1.5;
            target.r = 0;
            depth = 2;
          }
        } else if (role === "hold") {
          target.s = 1.28;
          target.y += Math.sin(this.clock * 1.7) * 9;
          target.r = Math.sin(this.clock * 0.9) * 4 + this.pointer.x * 6;
        } else {
          target.y = above - 140;
          target.x = tile.pose.x;
          target.o = 0;
        }
        if (final) Object.assign(tile.pose, target);
        else spring(tile.pose, tile.speed, target, dt, 60, 12);
      }
      const { x, y, s, r, o } = tile.pose;
      node.style.opacity = clamp(o).toFixed(3);
      node.style.visibility = o < 0.01 ? "hidden" : "visible";
      node.style.zIndex = String(Math.round(10 + depth * 5));
      node.style.transform = `translate(${x.toFixed(2)}px, ${y.toFixed(2)}px) translate(-50%, -50%) rotate(${r.toFixed(2)}deg) scale(${Math.max(0, s).toFixed(4)})`;
      node.dataset.held = String(role === "hold" || (role === "pour" && tile.t < 0));
    }
  }

  /** Up over the rim, down into the liquid and gone behind the front lip. */
  private pour(tile: Tile, dt: number, heldY: number) {
    const { width, mouthY } = this.stage;
    const middle = width / 2;
    if (tile.splashed) {
      tile.pose.o = 0;
      return;
    }
    if (tile.t < 0) {
      tile.t += dt;
      const waiting = tile.t < -HELD;
      if (!waiting) {
        spring(tile.pose, tile.speed, { x: middle, y: heldY, s: 1.15, r: 0, o: 1 }, dt, 70, 13);
      }
      if (tile.t >= 0) tile.from = { ...tile.pose };
      return;
    }
    tile.t += dt;
    const k = clamp(tile.t / THROW);
    const e = easeIn(k) * 0.45 + k * 0.55;
    const { from, pose } = tile;
    const peak = Math.min(from.y, mouthY) - 90;
    const bend = (a: number, b: number, c: number) =>
      (1 - e) ** 2 * a + 2 * (1 - e) * e * b + e * e * c;
    const sink = clamp((k - 0.84) / 0.16);
    pose.x = bend(from.x, mix(from.x, middle, 0.5), middle);
    pose.y = bend(from.y, peak, mouthY + 8) + sink * 60;
    pose.r = from.r + easeIn(k) * 200;
    pose.s = mix(from.s, 0.72, k) * (1 - sink * 0.4);
    pose.o = 1;
    tile.speed = still();
    if (k >= 1) {
      tile.splashed = true;
      pose.o = 0;
      this.wave(1);
      this.jump(0.55);
      this.sinceHop = 0;
    }
  }

  private renderCards(dt: number, final: boolean) {
    const { stage, clock } = this;
    const { app, focus } = this.state;
    const middle = stage.width / 2;
    // Nothing comes out while something is still on its way in.
    const inbound = [...this.tiles.values()].some(
      (tile) => tile.role === "pour" && !tile.splashed && tile.t > -HELD - 1.5,
    );
    let index = 0;
    for (const [id, card] of this.cards) {
      const node = this.nodes.get(id);
      const { slot, pose } = card;
      if (!node) continue;
      if (!slot) {
        node.style.visibility = "hidden";
        continue;
      }
      const main = id === app;
      if (card.t === null) {
        if (inbound || this.sinceCard < BETWEEN_CARDS) {
          node.style.visibility = "hidden";
          continue;
        }
        card.t = 0;
        this.sinceCard = 0;
        this.sinceHop = 0;
        this.burst(main ? 1 : 0.38);
      }
      const lifted = id === focus;
      const bob = Math.sin(clock * 1.35 + index * 0.9) * 2.5;
      const target = {
        x: slot.x,
        y: slot.y + (final ? 0 : bob) - (lifted ? 12 : 0),
        s: lifted ? 1.07 : 1,
        r: lifted ? 0 : slot.tilt,
        o: 1,
      };
      const ease = 1 - Math.exp(-dt * 12);
      if (final || card.t >= OUT) {
        if (final) Object.assign(pose, target, { rx: 0, ry: 0 });
        else spring(pose, card.speed, target, dt);
        pose.rx += ((lifted ? -this.tilt.y * 11 : 0) - pose.rx) * ease;
        pose.ry += ((lifted ? this.tilt.x * 14 : 0) - pose.ry) * ease;
      } else {
        card.t += dt;
        const k = clamp(card.t / OUT);
        const e = easeOut(k);
        pose.x = mix(middle, target.x, e);
        pose.y = mix(stage.mouthY, target.y, e) - Math.sin(k * Math.PI) * (main ? 90 : 54);
        pose.s = mix(0.2, 1, over(k));
        pose.r = mix((index % 2 ? 1 : -1) * 24, target.r, k);
        pose.rx = (1 - k) * 25;
        pose.ry = mix(main ? 540 : 900, 0, e);
        pose.o = 1;
        if (k >= 1) card.speed = still();
      }
      const w = slot.width;
      node.style.visibility = "visible";
      node.style.zIndex = String(lifted ? 90 : main ? 60 : card.t < OUT ? 70 : 20 + index);
      node.style.transform = `translate(${(pose.x - w / 2).toFixed(2)}px, ${(pose.y - (w * CARD_RATIO) / 2).toFixed(2)}px) rotateX(${pose.rx.toFixed(2)}deg) rotateY(${pose.ry.toFixed(2)}deg) rotateZ(${pose.r.toFixed(2)}deg) scale(${pose.s.toFixed(4)})`;
      const shine = lifted ? 0.5 + this.tilt.x * 0.55 : ((clock * 0.3 + index * 0.17) % 2.4) - 0.3;
      node.style.setProperty("--shine", `${((shine - 0.5) * 160).toFixed(1)}%`);
      index += 1;
    }
  }

  /** A line of light for each link, leaving from the cards' own edges. */
  private renderThreads(dt: number) {
    const context = this.clear(this.parts.threads);
    if (!context) return;
    this.particles.draw(context, true);
    const { links, focus, app, cards } = this.state;
    const wanted = app
      ? cards.map((id) => ({ id: `${id}>app`, from: id, to: app }))
      : links;
    const arrivals = new Map<string, number>();
    for (const link of wanted) {
      const a = this.cards.get(link.from);
      const b = this.cards.get(link.to);
      if (!a?.slot || !b?.slot || a.t === null || b.t === null) continue;
      if (a.t < OUT || b.t < OUT) continue;
      const progress = Math.min(1, (this.drawn.get(link.id) ?? 0) + dt / DRAW);
      this.drawn.set(link.id, progress);
      const nth = arrivals.get(link.to) ?? 0;
      arrivals.set(link.to, nth + 1);
      const leaves = arrivals.get(`${link.from}<`) ?? 0;
      arrivals.set(`${link.from}<`, leaves + 1);
      const side = Math.sign(b.pose.x - a.pose.x) || 1;
      const half = (card: Card) => ((card.slot?.width ?? 0) * CARD_RATIO * card.pose.s) / 2 - 3;
      const same = Math.abs(a.pose.y - b.pose.y) < half(a);
      const down = b.pose.y > a.pose.y;
      const ax = a.pose.x + side * a.slot.width * (0.14 + (leaves % 3) * 0.1);
      const bx = b.pose.x - side * b.slot.width * (0.14 + (nth % 3) * 0.1);
      const ay = a.pose.y + (same || !down ? -half(a) : half(a));
      const by = b.pose.y + (same || down ? -half(b) : half(b));
      const bow = same
        ? -Math.min(52, 18 + Math.abs(bx - ax) * 0.07)
        : (down ? 1 : -1) * Math.max(26, Math.abs(by - ay) * 0.5);
      const points: [number, number][] = [];
      const e = easeOut(progress);
      for (let i = 0; i <= 32; i += 1) {
        const t = (i / 32) * e;
        const u = 1 - t;
        points.push([
          u ** 3 * ax + 3 * u * u * t * mix(ax, bx, same ? 0.12 : 0) + 3 * u * t * t * mix(ax, bx, same ? 0.88 : 1) + t ** 3 * bx,
          u ** 3 * ay + 3 * u * u * t * (ay + bow) + 3 * u * t * t * (same ? by + bow : by - bow) + t ** 3 * by,
        ]);
      }
      const about = focus === link.from || focus === link.to;
      const strength = focus && this.cards.has(focus) ? (about ? 1 : 0.22) : 0.72;
      const trace = () => {
        context.beginPath();
        points.forEach(([x, y], i) => (i ? context.lineTo(x, y) : context.moveTo(x, y)));
        context.stroke();
      };
      context.lineCap = "round";
      context.strokeStyle = `rgba(90,155,255,${0.16 * strength})`;
      context.lineWidth = about ? 11 : 8;
      trace();
      context.strokeStyle = `rgba(160,205,255,${0.95 * strength})`;
      context.lineWidth = about ? 2.2 : 1.6;
      trace();
      if (progress < 1) {
        const [x, y] = points[points.length - 1];
        const glow = context.createRadialGradient(x, y, 0, x, y, 18);
        glow.addColorStop(0, "rgba(240,248,255,0.95)");
        glow.addColorStop(0.3, "rgba(129,186,255,0.6)");
        glow.addColorStop(1, "rgba(129,186,255,0)");
        context.fillStyle = glow;
        context.fillRect(x - 18, y - 18, 36, 36);
      }
    }
  }
}
