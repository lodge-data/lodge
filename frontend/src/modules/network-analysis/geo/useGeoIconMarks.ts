/**
 * The pane's icon marks: which nodes get one, whether they are drawn as icons
 * at all right now, and the texture they are drawn from.
 *
 * Split out of the canvas for the reason the basemap and the 3D set are: it is
 * a self-contained conversation -- the ontology's declarations, a mode
 * decision, an async texture build -- that the canvas only consumes the result
 * of. Keeping it inline meant three pieces of state and an effect sitting
 * between the scene and the layers.
 *
 * THE ORDER MATTERS AND IS NOT OBVIOUS. The mode is decided from the CANDIDATE
 * count, not from what is currently drawn, so the pane knows it would draw 900
 * icons and declines. Then the atlas is built only for the mode that draws
 * them, so a pane sitting in dots never fetches a glyph, never rasterizes, and
 * never holds a texture.
 */

import { useMemo, useState } from "react";
import * as tablerIcons from "@tabler/icons-react";
import type { Layer } from "@deck.gl/core";

import {
  buildGeoIconMarks,
  createGeoIconBackgroundLayer,
  createGeoIconLayer,
  discDataSuppressingIcons,
  filterGeoIconMarks,
  iconSuppressedIndices,
  geoIconNamesInUse,
} from "./geoIconMarks";
import {
  drawGeoIconAtlas,
  geoIconAtlasKey,
  resolveTablerIconNodeSet,
} from "./geoIconAtlas";
import { geoMarkMode, type GeoMarkMode } from "./geoMarkMode";
import type { GeoNodeBinaryData, GeoScene } from "./geoScene";
import type { GeoTheme } from "./geoBasemap";

export interface UseGeoIconMarksArgs {
  scene: GeoScene | null;
  /** Nodes excluded by the pane filters. Icons must honor the same visibility
   *  contract as discs, arcs, and labels or a filtered map still shows every
   *  facility as a glyph. */
  hiddenIds?: ReadonlySet<string>;
  /** Entity type name to declared Tabler icon name. */
  iconByType: ReadonlyMap<string, string>;
  zoom: number;
  /** True when this mode draws individual marks. */
  enabled: boolean;
  /** Visible individual scene indices, including unclustered cluster members. */
  indices: readonly number[];
  /** Given the SCENE index, exactly like the disc layer's own handler. */
  onSelectIndex?: (sceneIndex: number) => void;
  /** The ground-elevation correction, which the icons take unchanged from the
   *  discs so that one mark cannot be at two heights. */
  knownModelMatrix?: number[];
  /** Flat-plane correction for marks whose elevation is not sampled yet. */
  unknownModelMatrix?: number[];
  theme: GeoTheme;
}

export interface GeoIconMarksResult {
  /** Background plate and glyph, or null when the pane is drawing dots. */
  layers: Layer[] | null;
  /** The disc layer's data with the iconed nodes suppressed, or null when the
   *  disc layer should draw the scene unchanged. */
  discData: GeoNodeBinaryData | null;
  /** Scene indices currently drawn as glyphs, so any OTHER layer built from
   *  the scene can suppress their discs too. Empty while drawing dots. */
  suppressedIndices: ReadonlySet<number>;
  /** What the pane is drawing, for a caller that wants to say so. */
  mode: GeoMarkMode;
  /** Set when the atlas could not be built. The icons fall back to discs, and
   *  the pane says why: the only way to get here is an operator declaring an
   *  icon name that does not exist, which is a five-second fix and an
   *  impossible one to guess at. */
  fault: string | null;
}

export function useGeoIconMarks({
  scene,
  hiddenIds,
  iconByType,
  zoom,
  enabled,
  indices,
  onSelectIndex,
  knownModelMatrix,
  unknownModelMatrix,
  theme,
}: UseGeoIconMarksArgs): GeoIconMarksResult {
  // The caller supplies only individual marks in the current frame.
  const marks = useMemo(
    () =>
      scene && enabled
        ? buildGeoIconMarks({
            scene,
            iconByType,
            indices: indices.filter(
              (index) => !hiddenIds?.has(scene.getNodeId(index)),
            ),
          })
        : null,
    [enabled, hiddenIds, iconByType, indices, scene],
  );

  // Hysteretic, so the decision needs to know what it currently is -- which
  // makes the mode STATE that depends on the camera rather than a pure
  // derivation of it.
  //
  // Adjusted during render rather than in an effect. An effect would render
  // once with the stale mode, run, and render again, so every crossing of the
  // threshold would show one frame of the wrong marks; React re-runs this
  // component immediately instead, before anything is committed to the screen.
  //
  // It cannot loop, and that is a property of the decision rather than of this
  // call: applying it twice with the same inputs returns the same answer,
  // because a mode that passed the tighter entering test also passes the
  // looser leaving one.
  const [mode, setMode] = useState<GeoMarkMode>("dots");
  const nextMode = geoMarkMode({
    zoom,
    iconCandidateCount: marks?.length ?? 0,
    current: mode,
  });
  if (nextMode !== mode) setMode(nextMode);

  const names = useMemo(() => (marks ? geoIconNamesInUse(marks) : []), [marks]);
  // The atlas is keyed on the icon SET, not on the marks: a pan that changes
  // which entities are on screen almost never changes which types are, and
  // rebuilding the texture would re-upload it for nothing.
  const atlasKey = useMemo(() => geoIconAtlasKey(names), [names]);

  // Built in a memo rather than behind an effect, because there is nothing to
  // wait for: the glyph geometry is already in the bundle and rasterizing a
  // handful of paths onto a small canvas is microseconds. An effect here would
  // mean one frame where the pane has decided on icons and has no texture,
  // which draws every mark as an untextured white square.
  //
  // Keyed on the atlas KEY, a string, so a pan that changes which entities are
  // on screen -- but not which TYPES -- reuses the same texture. deck compares
  // ``iconAtlas`` by reference, so a rebuild here would re-upload it.
  const built = useMemo(() => {
    if (nextMode !== "icons" || names.length === 0) return null;
    try {
      const { nodes, faults } = resolveTablerIconNodeSet(
        names,
        tablerIcons as unknown as Record<string, unknown>,
      );
      const drawableNames = Object.keys(nodes);
      if (drawableNames.length === 0) {
        return {
          atlas: null,
          drawableNames: new Set<string>(),
          fault: faults.join(" "),
        };
      }
      return {
        atlas: drawGeoIconAtlas({ names: drawableNames, nodes }),
        drawableNames: new Set(drawableNames),
        fault: faults.length > 0 ? faults.join(" ") : null,
      };
    } catch (cause) {
      // Named rather than swallowed. A blank atlas and a working one are the
      // same pixels, so an icon that failed to rasterize would otherwise be a
      // facility that is simply missing from the map.
      return {
        atlas: null,
        drawableNames: new Set<string>(),
        fault:
          cause instanceof Error
            ? cause.message
            : "The entity-type icons could not be drawn.",
      };
    }
    // ``atlasKey`` is the memo's real input: it is derived from ``names`` and
    // is what makes an identical set of types the same texture.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [atlasKey, nextMode]);

  // Icons are only actually on screen when the mode says so AND the texture
  // exists. A pane whose atlas threw keeps drawing discs, which is why the
  // fault is a notice rather than an empty map.
  const drawableMarks = useMemo(
    () =>
      marks && built?.atlas
        ? filterGeoIconMarks(marks, (_index, name) =>
            built.drawableNames.has(name),
          )
        : null,
    [built, marks],
  );
  const drawing =
    nextMode === "icons" && drawableMarks !== null && built?.atlas != null;

  const elevationMarks = useMemo(
    () =>
      drawing && drawableMarks && scene
        ? {
            known: filterGeoIconMarks(
              drawableMarks,
              (index) => scene.nodeElevationKnown[index] === 1,
            ),
            unknown: filterGeoIconMarks(
              drawableMarks,
              (index) => scene.nodeElevationKnown[index] !== 1,
            ),
          }
        : null,
    [drawableMarks, drawing, scene],
  );

  const layers = useMemo(
    () =>
      drawing && elevationMarks && built?.atlas
        ? (
            [
              [elevationMarks.known, knownModelMatrix, "known"],
              [elevationMarks.unknown, unknownModelMatrix, "unknown"],
            ] as const
          ).flatMap(([marks, modelMatrix, suffix]) => {
            if (!marks) return [];
            return [
              createGeoIconBackgroundLayer({
                marks,
                atlas: built.atlas,
                onClick: onSelectIndex,
                modelMatrix,
                id: `network-geo-icon-background-${suffix}`,
                theme,
                zoom,
              }) as unknown as Layer,
              createGeoIconLayer({
                marks,
                atlas: built.atlas,
                onClick: onSelectIndex,
                modelMatrix,
                id: `network-geo-icon-${suffix}`,
                theme,
                zoom,
              }) as unknown as Layer,
            ];
          })
        : null,
    [
      built,
      drawing,
      elevationMarks,
      knownModelMatrix,
      onSelectIndex,
      theme,
      unknownModelMatrix,
      zoom,
    ],
  );

  // Only while the icons are actually on screen. A pane that decided on icons
  // but whose atlas has not resolved yet must keep drawing its discs, or the
  // marks disappear for the length of a fetch.
  const discData = useMemo(
    () =>
      drawing && drawableMarks && scene
        ? discDataSuppressingIcons(scene, drawableMarks)
        : null,
    [drawableMarks, drawing, scene],
  );

  const suppressedIndices = useMemo(
    () =>
      drawing && drawableMarks
        ? iconSuppressedIndices(drawableMarks)
        : new Set<number>(),
    [drawableMarks, drawing],
  );

  return {
    layers,
    discData,
    suppressedIndices,
    mode: nextMode,
    fault: nextMode === "icons" ? (built?.fault ?? null) : null,
  };
}
