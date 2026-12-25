/**
 * The buildings on the map, and what to say when there are none.
 *
 * Split out of the canvas for the reason ``useGeoBasemap`` is: it is a
 * self-contained conversation with the 3D tiles proxy -- which set, under which
 * token, whether it answered, and what a click on a building resolves to --
 * that the canvas only consumes the result of.
 *
 * The layer is deliberately NOT camera dependent. ``Tile3DLayer`` runs its own
 * traversal against the viewport deck.gl hands it, so rebuilding the layer on
 * every frame of a drag would discard a loaded neighbourhood to tell the
 * loader something it already knows.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import type { Layer } from "@deck.gl/core";

import type { GeoTheme } from "./geoBasemap";
import {
  addTilesetCredits,
  tiles3dAttribution,
} from "./geoTiles3dAttribution";
import {
  createTiles3dLayer,
  fetchTiles3dConfig,
  probeTiles3dRoot,
  resolveTiles3dEntity,
  tiles3dPickedKey,
  type Tiles3DConfig,
  type Tiles3DPickedTile,
  type Tiles3DUnavailableReason,
} from "./geoTiles3d";

export interface UseGeoTiles3dArgs {
  projectId: string;
  /** Which configured set this pane draws. */
  set: string;
  theme: GeoTheme;
  /** Off while the operator has the buildings hidden. No configuration is
   *  fetched and no layer is built, so a pane that does not want them costs
   *  nothing at all. */
  enabled: boolean;
  /** Where a picked building sends the selection. Absent means the buildings
   *  are drawn but not pickable, which is what keeps an unarmed 3D layer from
   *  swallowing clicks meant for the dots underneath. */
  onSelectNode?: (entityId: string | null) => void;
}

export interface GeoTiles3d {
  /** The self-hosted tile set's layer, or null when no set is available. */
  layer: Layer | null;
  /** The credit the SET declares for itself, or null when it declares none or
   *  is not drawn.
   *
   *  Derived from the same value that decides the layer rather than from a
   *  second condition: a declared owner is shown for exactly as long as their
   *  geometry is on screen, and there is no separate flag that can drift away
   *  from it. Most sets declare nothing, because a deployment's own model
   *  belongs to the deployment -- see ``geoTiles3dAttribution``. */
  attribution: string | null;
  unavailable: Tiles3DUnavailableReason | null;
  /** The proxy's own sentence for the refusal, when it gave one. */
  unavailableDetail: string | null;
  /** Set when the last pick landed on a building the pane could not turn into
   *  an entity. Stated rather than swallowed: a click that selects nothing is
   *  otherwise indistinguishable from a click that missed. */
  pickNotice: string | null;
}

/** What the pane says when a building resolved to nothing. Each case is a
 *  different thing for an operator to do, which is why they are not one
 *  sentence: a set with no batch table was converted without entity keys, a
 *  missing property is a declaration naming the wrong column, an ambiguous
 *  tile was converted with several buildings batched together, and an
 *  unmatched key is an ontology gap. */
const PICK_NOTICE: Record<string, string> = {
  no_batch_table:
    "This building carries no entity keys. The tile set was converted without them.",
  key_absent:
    "This building carries no value for the declared entity key property.",
  ambiguous:
    "This tile batches several buildings, so a click cannot say which one. The set needs one feature per tile to be selectable.",
  unmatched: "No entity in this project matches this building's key.",
};

export function useGeoTiles3d({
  projectId,
  set,
  theme,
  enabled,
  onSelectNode,
}: UseGeoTiles3dArgs): GeoTiles3d {
  // Bumped when the proxy says the deployment's set changed under this open
  // pane, which re-runs the configuration fetch below.
  const [configToken, setConfigToken] = useState(0);
  // Which question is being asked. Everything the answers carry is stamped
  // with it and discarded at READ time when it no longer matches: a config or
  // a refusal belonging to a previous set must not decide what this one draws,
  // and clearing it in an effect would be a render cascade for a fact that is
  // already knowable here.
  const key = `${projectId}|${set}|${configToken}`;
  const [config, setConfig] = useState<{
    key: string;
    config: Tiles3DConfig;
  } | null>(null);
  // A reason observed on the ROOT request, as opposed to one the configuration
  // stated. The loader reports failures as messages rather than statuses, so
  // this probe is the only place a status can be turned into a reason.
  const [probedReason, setProbedReason] = useState<{
    key: string;
    reason: Tiles3DUnavailableReason;
  } | null>(null);
  const [pickNotice, setPickNotice] = useState<{
    key: string;
    notice: string;
  } | null>(null);
  // Credits the tilesets themselves declared, on top of the required pair.
  // Stamped with the question they belong to like everything else here: a
  // credit for a set the pane has stopped drawing is a claim about the map
  // that is no longer true.
  const [credits, setCredits] = useState<{
    key: string;
    credits: readonly string[];
  }>({ key: "", credits: [] });

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    void fetchTiles3dConfig(projectId, set, {
      signal: controller.signal,
    }).then((next) => {
      if (!controller.signal.aborted) setConfig({ key, config: next });
    });
    return () => controller.abort();
  }, [enabled, key, projectId, set]);

  const activeConfig = config?.key === key ? config.config : null;
  const source = activeConfig?.source ?? null;
  const root = activeConfig?.root ?? null;
  const entityKey = activeConfig?.entityKey ?? null;

  // Learn the ROOT's status before the loader is pointed at it. Without this a
  // set whose host is not allowlisted and one whose tile server is merely down
  // are the same silent absence. The proxy answers this request with a week of
  // cache and an ETag, so the loader's own fetch of the same URL a moment
  // later is a browser cache hit rather than a second round trip.
  useEffect(() => {
    if (!enabled || !source || !root) return;
    const controller = new AbortController();
    void probeTiles3dRoot(projectId, set, source, root, {
      signal: controller.signal,
    }).then((outcome) => {
      if (controller.signal.aborted || !outcome) return;
      if (outcome === "source_changed") {
        // The set changed while this pane was open. Reloading the
        // configuration rebuilds the layer under a new id, which drops every
        // tile the old one held, so two generations are never on screen
        // together.
        setConfigToken((token) => token + 1);
        return;
      }
      setProbedReason({ key, reason: outcome });
    });
    return () => controller.abort();
  }, [enabled, key, projectId, root, set, source]);

  const probed = probedReason?.key === key ? probedReason.reason : null;
  const unavailable = enabled ? (probed ?? activeConfig?.reason ?? null) : null;
  // Only the configuration route carries a sentence, so a reason latched from
  // the probe falls back to the static message for that reason.
  const unavailableDetail = probed ? null : (activeConfig?.detail ?? null);

  const handlePickTile = useCallback(
    (tile: Tiles3DPickedTile) => {
      if (!onSelectNode || !entityKey || !source) return;
      const outcome = tiles3dPickedKey(tile, entityKey.batch_property);
      if (outcome.status !== "resolved") {
        setPickNotice({ key, notice: PICK_NOTICE[outcome.status] });
        return;
      }
      setPickNotice(null);
      void resolveTiles3dEntity(
        projectId,
        set,
        source,
        entityKey,
        outcome.key,
      ).then((entityId) => {
        if (entityId) {
          setPickNotice(null);
          onSelectNode(entityId);
        } else {
          setPickNotice({ key, notice: PICK_NOTICE.unmatched });
        }
      });
    },
    [entityKey, key, onSelectNode, projectId, set, source],
  );

  // Fires once per loaded tile across a whole city, so it must not re-render
  // the pane unless something is genuinely new. ``addTilesetCredits`` returns
  // the SAME array when there is nothing to add, and React bails out on
  // reference equality.
  const handleCredit = useCallback(
    (copyright: unknown) => {
      setCredits((previous) => {
        const base = previous.key === key ? previous.credits : [];
        const next = addTilesetCredits(base, copyright);
        if (next === previous.credits && previous.key === key) return previous;
        return { key, credits: next };
      });
    },
    [key],
  );

  const layer = useMemo(
    () =>
      enabled && source && root && !unavailable
        ? (createTiles3dLayer({
            projectId,
            set,
            source,
            root,
            theme,
            // Armed only when there is both a handler and a declaration to
            // resolve with. A pickable layer with nothing behind it would
            // swallow every click meant for the facilities underneath.
            onPickTile:
              onSelectNode && entityKey ? handlePickTile : undefined,
            onCredit: handleCredit,
          }) as unknown as Layer)
        : null,
    [
      enabled,
      entityKey,
      handleCredit,
      handlePickTile,
      onSelectNode,
      projectId,
      root,
      set,
      source,
      theme,
      unavailable,
    ],
  );

  return {
    layer,
    // One expression, one condition: the credit exists exactly when the layer
    // does. There is no branch here that can be got wrong independently.
    attribution: tiles3dAttribution(
      layer !== null,
      credits.key === key ? credits.credits : [],
    ),
    unavailable,
    unavailableDetail,
    pickNotice: pickNotice?.key === key ? pickNotice.notice : null,
  };
}
