import { Particles } from "./brewParticles";
import { Frames, paintFrames, POT } from "./potion";

/** What a tile is doing: circling the pot, held over it, or thrown in. */
export type TileRole = "orbit" | "hold" | "pour" | "gone";

export interface SceneState {
  /** ``inside`` tiles went in before this page opened, so they are not thrown again. */
  tiles: { id: string; role: TileRole; inside?: boolean }[];
  /** The tile the person is pointing at, here or in the text. */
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
  potion: HTMLCanvasElement;
  splash: HTMLCanvasElement;
  sparks: HTMLCanvasElement;
}

interface Pose {
  x: number;
  y: number;
  s: number;
  r: number;
  o: number;
}
/** The size of the element the scene draws in, and where the pot is in it. */
interface Stage {
  width: number;
  height: number;
  /** Top of the liquid, and how wide the pot is. */
  mouthY: number;
  potWidth: number;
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
const THROW = 0.95;
const HELD = 1.15;

const clamp = (value: number, low = 0, high = 1) => Math.min(high, Math.max(low, value));
const mix = (a: number, b: number, k: number) => a + (b - a) * k;
const easeIn = (k: number) => k ** 3;
const still = (): Pose => ({ x: 0, y: 0, s: 0, r: 0, o: 0 });

/** Moves a pose toward a target like a spring that settles with one small
 * overshoot. */
function spring(pose: Pose, speed: Pose, target: Pose, dt: number, stiff = 90, damp = 15) {
  for (const key of ["x", "y", "s", "r", "o"] as const) {
    speed[key] += ((target[key] - pose[key]) * stiff - speed[key] * damp) * dt;
    pose[key] += speed[key] * dt;
  }
}

/** The landing page's pot. What the person picks goes in, and it answers when
 * they type. */
export class BrewScene {
  private state: SceneState = {
    tiles: [], focus: null, above: 0, pot: 1,
  };
  private readonly tiles = new Map<string, Tile>();
  private readonly nodes = new Map<string, HTMLElement>();
  private readonly particles = new Particles();
  private readonly calm = new Frames("potion", 24, POT.potion);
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
  private hop = 9;
  private hopPower = 0;
  private motes = 0;
  private frame = 0;
  private last = 0;
  private visible = true;
  private pointer = { x: 0, y: 0 };

  private readonly parts: SceneParts;

  constructor(parts: SceneParts) {
    this.parts = parts;
    this.resize();
    const { signal } = this.aborter;
    void this.calm.load(signal).then(() => {
      if (this.calmMotion) this.settle();
      if (!signal.aborted) void this.crown.load(signal);
    });
  }

  destroy() {
    this.aborter.abort();
    this.stop();
    for (const frames of [this.calm, this.crown]) frames.close();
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

  resize() {
    const { stage, potion, splash, sparks, back, front, shadow } = this.parts;
    const width = stage.clientWidth;
    const height = stage.clientHeight;
    if (!width || !height) return;
    const pot = Math.min(width * 0.4, height * 0.42, 340);
    this.box = pot / POT.body;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    sparks.width = Math.round(width * ratio);
    sparks.height = Math.round(height * ratio);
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

  /** Everything where it ends up, for people who asked for less motion. */
  private settle() {
    this.potScale = this.state.pot;
    this.measure();
    this.splashAge = 9;
    for (const tile of this.tiles.values()) if (tile.role === "pour") tile.splashed = true;
    this.render(0, true);
  }

  private render(dt: number, final = false) {
    this.clock += dt;
    this.potScale += (this.state.pot - this.potScale) * (1 - Math.exp(-dt * 4));
    this.measure();
    this.ripple = Math.max(0, this.ripple - dt * 1.8);
    this.splashAge += dt;
    this.hop += dt;
    this.renderTiles(dt, final);
    this.renderPot(dt);
    const context = this.clear(this.parts.sparks);
    if (context) {
      this.particles.step(dt);
      this.particles.draw(context);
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
    const { parts, stage, clock } = this;
    let lift = 0;
    let turn = 0;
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
    const left = stage.width / 2 - this.box / 2;
    const top = stage.height - 16 - this.box * POT.bottom;
    const place = (y: number, r: number, x: number, z: number) =>
      `translate(${left}px, ${top - y}px) rotate(${r.toFixed(3)}deg) scale(${(x * this.potScale).toFixed(4)}, ${(z * this.potScale).toFixed(4)})`;
    parts.back.style.transform = parts.front.style.transform = place(lift, turn, wide, tall);
    const air = Math.min(1, lift / 40);
    parts.shadow.style.transform = place(0, 0, wide * (1 - air * 0.18), 1 - air * 0.1);
    parts.shadow.style.opacity = (1 - air * 0.45).toFixed(3);

    this.potionClock += dt * 18 * (0.65 + this.ripple * 0.5);
    paintFrames(parts.potion, this.calm, this.potionClock, true, 1 + this.ripple * 0.3);
    paintFrames(parts.splash, this.crown, this.splashAge * 24, false);

    const x = stage.width / 2;
    const light = clamp(0.34 + this.ripple * 0.2);
    const reach = 0.72 + this.ripple * 0.05;
    const lean = this.pointer.x * 5;
    parts.raysA.style.opacity = light.toFixed(3);
    parts.raysB.style.opacity = (light * 0.8).toFixed(3);
    parts.raysA.style.transform = `translate(${x}px, ${stage.mouthY}px) rotate(${(Math.sin(clock * 0.23) * 5 + lean).toFixed(2)}deg) scale(${reach.toFixed(3)})`;
    parts.raysB.style.transform = `translate(${x}px, ${stage.mouthY}px) rotate(${(Math.sin(clock * 0.17 + 1.3) * -7 + lean).toFixed(2)}deg) scale(${reach.toFixed(3)}, ${(reach * 0.94).toFixed(3)})`;
    parts.haze.style.opacity = clamp(0.45 + this.ripple * 0.3).toFixed(3);
    parts.haze.style.transform = `translate(${x}px, ${stage.mouthY}px) scale(${(stage.potWidth / 300).toFixed(3)})`;
    parts.pool.style.opacity = 0.6.toFixed(3);
    parts.pool.style.transform = `translate(${x}px, ${stage.height - 40}px)`;
    this.motes += dt * (2.4 + this.ripple * 6);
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
    }
  }
}
