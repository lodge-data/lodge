interface Particle {
  kind: "drop" | "mote";
  x: number;
  y: number;
  vx: number;
  vy: number;
  r: number;
  life: number;
  max: number;
  turn: number;
  floor: number;
}

const FULL = Math.PI * 2;
const some = (low: number, high: number) => low + Math.random() * (high - low);

/** Droplets and the motes that drift off the liquid. */
export class Particles {
  private items: Particle[] = [];

  splash(x: number, y: number, count: number, power: number) {
    for (let i = 0; i < count; i += 1) {
      const angle = -Math.PI / 2 + some(-1.1, 1.1);
      const speed = some(180, 440) * power;
      this.items.push({
        kind: "drop", x, y,
        vx: Math.cos(angle) * speed, vy: Math.sin(angle) * speed,
        r: some(1.6, 5), life: 0, max: some(0.7, 1.3), turn: 0, floor: y + 6,
      });
    }
  }

  mote(x: number, y: number, width: number) {
    this.items.push({
      kind: "mote", x: x + some(-0.4, 0.4) * width, y: y - some(0, 10),
      vx: some(-4, 4), vy: -some(22, 56),
      r: some(0.8, 2.6), life: 0, max: some(2.6, 5), turn: some(0, 6), floor: 0,
    });
  }

  step(dt: number) {
    for (const item of this.items) {
      item.life += dt;
      item.x += item.vx * dt;
      item.y += item.vy * dt;
      if (item.kind === "drop") item.vy += 900 * dt;
      else item.x += Math.sin(item.turn + item.life * 1.7) * 9 * dt;
    }
    this.items = this.items.filter(
      (item) =>
        item.life < item.max && !(item.kind === "drop" && item.vy > 0 && item.y > item.floor),
    );
  }

  draw(context: CanvasRenderingContext2D) {
    for (const item of this.items) {
      const age = item.life / item.max;
      const mote = item.kind === "mote";
      const r = mote ? item.r * 3 : item.r;
      const shift = mote ? 0 : r * 0.3;
      const alpha = mote ? Math.sin(Math.PI * age) * 0.85 : 1 - age;
      const light = context.createRadialGradient(item.x - shift, item.y - shift, 0, item.x, item.y, r);
      light.addColorStop(0, `rgba(222,238,255,${alpha})`);
      light.addColorStop(mote ? 0.35 : 0.5, `rgba(129,186,255,${alpha * (mote ? 0.55 : 0.95)})`);
      light.addColorStop(1, mote ? "rgba(129,186,255,0)" : `rgba(61,130,240,${alpha * 0.85})`);
      context.fillStyle = light;
      context.beginPath();
      context.arc(item.x, item.y, r, 0, FULL);
      context.fill();
    }
  }
}
