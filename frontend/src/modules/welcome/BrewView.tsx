import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type PointerEvent,
  type ReactNode,
} from "react";

import { BrewScene, type SceneParts, type TileRole } from "./brewScene";
import { clay } from "./potion";

export interface BrewTile {
  id: string;
  role: TileRole;
  inside?: boolean;
  /** A mark set into a clay tile, or the name of a clay sheet. */
  mark?: ReactNode;
  sheet?: "document" | "email" | "spreadsheet";
  label?: string;
  onClick?: () => void;
}

/** The pot from the landing page, next to every step. */
export function BrewView({
  tiles,
  focus,
  onFocus,
  above,
  caption,
  poke,
}: {
  tiles: BrewTile[];
  focus: string | null;
  onFocus: (id: string | null) => void;
  /** Shown over the pot, which moves down to make room. */
  above: ReactNode;
  caption: string | null;
  /** Changes with each thing the person types. */
  poke: string;
}) {
  const scene = useRef<BrewScene | null>(null);
  const parts = useRef<Partial<SceneParts>>({});
  const nodes = useRef(new Map<string, HTMLElement>());
  const top = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState(0);
  const part = (name: keyof SceneParts) => (node: HTMLElement | null) => {
    if (node) Object.assign(parts.current, { [name]: node });
  };
  const node = useCallback(
    (id: string) => (element: HTMLElement | null) => {
      if (element) nodes.current.set(id, element);
      else nodes.current.delete(id);
      scene.current?.attach(id, element);
    },
    [],
  );

  useLayoutEffect(() => {
    const brew = new BrewScene(parts.current as SceneParts);
    scene.current = brew;
    for (const [id, element] of nodes.current) brew.attach(id, element);
    const stage = parts.current.stage as HTMLElement;
    const sizes = new ResizeObserver(() => {
      brew.resize();
      setRoom(top.current?.offsetHeight ?? 0);
    });
    sizes.observe(stage);
    if (top.current) sizes.observe(top.current);
    const seen = new IntersectionObserver(([entry]) => brew.setVisible(entry.isIntersecting));
    seen.observe(stage);
    brew.start();
    return () => {
      sizes.disconnect();
      seen.disconnect();
      brew.destroy();
      scene.current = null;
    };
  }, []);

  useLayoutEffect(() => {
    scene.current?.set({
      tiles: tiles.map(({ id, role, inside }) => ({ id, role, inside })),
      focus,
      above: room ? room + 24 : 0,
      pot: room ? 0.78 : 1,
    });
  });

  const first = useRef(poke);
  useEffect(() => {
    if (first.current !== poke) scene.current?.poke();
    first.current = poke;
  }, [poke]);

  const move = (event: PointerEvent<HTMLElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    scene.current?.point(
      ((event.clientX - box.left) / box.width) * 2 - 1,
      ((event.clientY - box.top) / box.height) * 2 - 1,
    );
  };
  const hover = (id: string) => ({
    onPointerEnter: () => onFocus(id),
    onPointerLeave: () => onFocus(null),
  });

  return (
    <div className="lw-brew" ref={part("stage")} onPointerMove={move}>
      <div className="lw-pool" ref={part("pool")} />
      <div className="lw-rays" data-fan="a" ref={part("raysA")} />
      <div className="lw-rays" data-fan="b" ref={part("raysB")} />
      <img className="lw-pot" ref={part("shadow")} src={clay("shadow")} alt="" />
      <div className="lw-pot" ref={part("back")}>
        <img src={clay("cauldron-back")} alt="" />
        <canvas ref={part("potion")} aria-hidden />
      </div>
      <div className="lw-tiles">
        {tiles.map((tile) => (
          <div
            key={tile.id}
            ref={node(tile.id)}
            className="lw-tile"
            aria-hidden
            data-can={tile.onClick !== undefined}
            onClick={tile.onClick}
            {...(tile.onClick ? hover(tile.id) : {})}
          >
            <img src={clay(tile.sheet ? `sheet-${tile.sheet}` : "tile")} alt="" />
            {tile.mark ? <span>{tile.mark}</span> : null}
            {tile.label ? <b>{tile.label}</b> : null}
          </div>
        ))}
      </div>
      <div className="lw-pot" data-front ref={part("front")}>
        <canvas ref={part("splash")} aria-hidden />
        <img
          src={clay("cauldron-front")}
          alt=""
          onPointerEnter={() => scene.current?.poke(0.5)}
          onClick={() => scene.current?.bump()}
        />
      </div>
      <div className="lw-haze" ref={part("haze")} />
      <canvas className="lw-layer" ref={part("sparks")} aria-hidden />
      <div className="lw-above" ref={top}>
        {above}
        {caption ? <p key={caption}>{caption}</p> : null}
      </div>
    </div>
  );
}
