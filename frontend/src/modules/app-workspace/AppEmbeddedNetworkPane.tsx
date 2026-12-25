import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type MutableRefObject,
} from "react";
import type { NetworkSourceSelection } from "@/modules/network-analysis/DatasetSwitcher";
import { NetworkGraphPane } from "@/modules/network-analysis/NetworkGraphPane";
import type { NetworkPaneHandle } from "@/modules/network-analysis/paneHandle";
import type { EmbeddedNetworkCommand } from "./appEmbeddedNetwork";
import {
  watchEmbeddedNetworkState,
  type EmbeddedNetworkPaneState,
} from "./appEmbeddedNetworkState";
import {
  applyEmbeddedNetworkCommand,
  parseEmbeddedNetwork,
} from "./appEmbeddedNetworkPaneConfig";

/** How often the frame reads the pane's state. The workspace snapshot polls
 *  the same handle at the same cadence; matching it keeps one clock in the
 *  product rather than two that drift. */
const STATE_POLL_MS = 500;

export function AppEmbeddedNetworkPane({
  initialData,
  commandRef,
  onCardLink,
  onOpenEntityPage,
  onPaneState,
}: {
  initialData: Record<string, unknown>;
  commandRef: MutableRefObject<EmbeddedNetworkCommand | null>;
  /** Delivers a summary-card ``action`` link click to the embedding app. */
  onCardLink?: (action: string, entityId: string) => void;
  /** Asks the host to open an entity's page: the frame is sandboxed and
   *  cannot open a tab itself. */
  onOpenEntityPage?: (entityId: string) => void;
  /** Reports what the map is showing, whenever that changes. */
  onPaneState?: (state: EmbeddedNetworkPaneState) => void;
}) {
  const [parsed] = useState(() => parseEmbeddedNetwork(initialData));
  const [source, setSource] = useState(parsed.source);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const sourceRef = useRef(source);
  const handleRef = useRef<NetworkPaneHandle | null>(null);

  const changeSource = useCallback((next: NetworkSourceSelection) => {
    sourceRef.current = next;
    setSource(next);
  }, []);

  const publishHandle = useCallback(
    (handle: NetworkPaneHandle | null) => {
      handleRef.current = handle;
      if (!handle) {
        commandRef.current = null;
        return;
      }
      commandRef.current = (rawCommand) =>
        applyEmbeddedNetworkCommand({
          rawCommand,
          currentSource: sourceRef.current,
          changeSource,
          setFiltersOpen,
          handle,
          visibility: parsed.visibility,
          lockView: parsed.lockView,
        });
    },
    [changeSource, commandRef, parsed],
  );

  useEffect(
    () => () => {
      commandRef.current = null;
    },
    [commandRef],
  );

  // The pane has no state-changed event to subscribe to -- its handle is a
  // pull interface, which is also how the workspace snapshot reads it. Poll
  // at the same cadence and post only when the answer actually changed, so
  // an idle map costs one structural compare per tick and no messages, and
  // a pan that changes the count posts once.
  useEffect(() => {
    if (!onPaneState) return undefined;
    return watchEmbeddedNetworkState(
      () =>
        (handleRef.current?.getState() as
          Record<string, unknown> | undefined) ?? null,
      onPaneState,
      STATE_POLL_MS,
    );
  }, [onPaneState]);

  return (
    <NetworkGraphPane
      source={source}
      onSourceChange={changeSource}
      embedded
      isActive
      controlsOpen={filtersOpen}
      onControlsOpenChange={setFiltersOpen}
      handleRef={publishHandle}
      initialState={parsed.initialState}
      visibility={parsed.visibility}
      summaryCard={parsed.card}
      onCardLink={onCardLink}
      onOpenEntityPage={onOpenEntityPage}
    />
  );
}
