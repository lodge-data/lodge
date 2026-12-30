import { IconAppWindow, IconGitBranch } from "@tabler/icons-react";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent,
  type ReactNode,
} from "react";

import { useI18n } from "@/lib/i18n";
import { EntityTypeIcon } from "@/modules/admin/entityTypes/EntityTypeIcon";
import { cardsShown } from "./brewLayout";
import { BrewScene, type SceneParts, type TileRole } from "./brewScene";
import type { BuildResult } from "./model";
import { portraitFor } from "./portraits";
import { clay } from "./potion";
import type { BuildMap } from "./useBuildMap";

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

const FIELDS = 3;
const LINK_ROWS = 2;
interface Row {
  label: string;
  value: string;
  link?: boolean;
}
const readable = (name: string) => name.replaceAll("_", " ");

/** The pot from the landing page, next to every step. What goes in and what
 * comes out is this project's own: its files and systems, and its objects. */
export function BrewView({
  tiles,
  map,
  result,
  working,
  focus,
  onFocus,
  above,
  caption,
  poke,
  onOpenApp,
}: {
  tiles: BrewTile[];
  map: BuildMap;
  result: BuildResult;
  working: boolean;
  focus: string | null;
  onFocus: (id: string | null) => void;
  /** Shown over the pot, which moves down to make room. */
  above: ReactNode;
  caption: string | null;
  /** Changes with each thing the person types. */
  poke: string;
  onOpenApp: (() => void) | null;
}) {
  const { t: i18nT } = useI18n();
  const scene = useRef<BrewScene | null>(null);
  const parts = useRef<Partial<SceneParts>>({});
  const nodes = useRef(new Map<string, HTMLElement>());
  const top = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState(0);
  const [width, setWidth] = useState(900);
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

  const made = result.app ?? result.version;
  const shown = map.objects.slice(0, cardsShown(width));
  const hidden = map.objects.length - shown.length;
  const names = useMemo(
    () => new Map(map.objects.map((object) => [object.name, object.display_name])),
    [map.objects],
  );

  useLayoutEffect(() => {
    const brew = new BrewScene(parts.current as SceneParts);
    scene.current = brew;
    for (const [id, element] of nodes.current) brew.attach(id, element);
    const stage = parts.current.stage as HTMLElement;
    const sizes = new ResizeObserver(() => {
      brew.resize();
      setWidth(stage.clientWidth);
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
      cards: shown.map((object) => object.name),
      app: made?.id ?? null,
      links: map.links
        .filter((link) => link.from_entity_type !== link.to_entity_type)
        .map((link) => ({ id: link.id, from: link.from_entity_type, to: link.to_entity_type })),
      working,
      focus,
      above: room ? room + 24 : 0,
      pot: made ? 0.72 : shown.length > 4 ? 0.7 : shown.length || room ? 0.78 : 1,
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
    onPointerMove: (event: PointerEvent<HTMLElement>) => {
      const box = event.currentTarget.getBoundingClientRect();
      scene.current?.tiltCard(
        ((event.clientX - box.left) / box.width) * 2 - 1,
        ((event.clientY - box.top) / box.height) * 2 - 1,
      );
    },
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
      <img className="lw-burst" ref={part("burst")} src={clay("burst")} alt="" />
      <canvas className="lw-layer" ref={part("threads")} aria-hidden />
      <div className="lw-cards">
        {shown.map((object) => {
          const count = map.counts[object.name] ?? 0;
          const links = map.links
            .filter(
              (link) =>
                link.from_entity_type === object.name && link.to_entity_type !== object.name,
            )
            .slice(0, LINK_ROWS);
          const fields = object.properties
            .map((property) => String(property.name ?? ""))
            .filter((name) => name && !name.endsWith("_id"))
            .slice(0, FIELDS)
            .map(readable);
          return (
            <Card
              key={object.id}
              node={node(object.name)}
              hover={hover(object.name)}
              icon={<EntityTypeIcon icon={object.icon} />}
              portrait={clay(`portrait-${portraitFor(object.name)}`)}
              name={object.display_name}
              badge={
                count > 0 ? (
                  <Count
                    value={count}
                    text={(value) => i18nT("{value0} records", { value0: value })}
                  />
                ) : null
              }
              rows={[
                ...links.map((link) => ({
                  label: link.display_name,
                  value: names.get(link.to_entity_type) ?? readable(link.to_entity_type),
                  link: true,
                })),
                ...(fields.length ? [{ label: i18nT("Fields"), value: fields.join(", ") }] : []),
              ]}
            />
          );
        })}
        {made ? (
          <Card
            key={made.id}
            node={node(made.id)}
            hover={hover(made.id)}
            main
            icon={result.app ? <IconAppWindow /> : <IconGitBranch />}
            portrait={clay("portrait-app")}
            name={made.name}
            badge={result.app ? i18nT("App") : i18nT("Test version")}
            rows={
              shown.length
                ? [{ label: i18nT("Uses"), value: shown.map((object) => object.display_name).join(", ") }]
                : []
            }
            onOpen={onOpenApp}
          />
        ) : null}
      </div>
      <canvas className="lw-layer" ref={part("sparks")} aria-hidden />
      <div className="lw-above" ref={top}>
        {above}
        {caption ? <p key={caption}>{caption}</p> : null}
      </div>
      {hidden > 0 ? (
        <small className="lw-more">{i18nT("+{value0} more", { value0: hidden })}</small>
      ) : null}
    </div>
  );
}

function Card({
  node,
  hover,
  icon,
  portrait,
  name,
  badge,
  rows,
  main = false,
  onOpen = null,
}: {
  node: (element: HTMLElement | null) => void;
  hover: object;
  icon: ReactNode;
  portrait: string;
  name: string;
  badge: ReactNode;
  rows: Row[];
  main?: boolean;
  onOpen?: (() => void) | null;
}) {
  return (
    <article
      ref={node}
      className="lw-card"
      data-main={main}
      data-can={onOpen !== null}
      onClick={onOpen ?? undefined}
      {...hover}
    >
      <div className="lw-face">
        <i>{icon}</i>
        {badge ? <em>{badge}</em> : null}
        <img src={portrait} alt="" />
        <div>
          <h3 title={name}>{name}</h3>
          <dl>
            {rows.map(({ label, value, link }) => (
              <div key={label} data-link={link}>
                <dt>{label}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
        </div>
        <u />
      </div>
      <div className="lw-face" data-back />
    </article>
  );
}

/** A number that climbs to its value. */
function Count({ value, text }: { value: number; text: (value: number) => string }) {
  const [now, setNow] = useState(0);
  const from = useRef(0);
  useEffect(() => {
    const start = from.current;
    const began = performance.now();
    let frame = 0;
    const tick = (time: number) => {
      const k = Math.min(1, (time - began) / 900);
      const next = Math.round(start + (value - start) * (1 - (1 - k) ** 3));
      from.current = next;
      setNow(next);
      if (k < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [value]);
  return text(now);
}
