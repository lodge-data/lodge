import { RangeSetBuilder } from "@codemirror/state";
import { Decoration, type DecorationSet, WidgetType } from "@codemirror/view";
import type { TransformRealtimePeer } from "./useTransformRealtimeSource";

export function transformPeerCursorDecorations(
  peers: TransformRealtimePeer[],
  docLength: number,
): DecorationSet {
  const builder = new RangeSetBuilder<Decoration>();
  const sortedPeers = peers
    .filter((peer) => peer.cursor)
    .map((peer) => {
      const cursor = peer.cursor!;
      const anchor = clampOffset(cursor.anchor, docLength);
      const head = clampOffset(cursor.head, docLength);
      return {
        peer,
        from: Math.min(anchor, head),
        to: Math.max(anchor, head),
        head,
      };
    })
    .sort((left, right) => left.from - right.from || left.to - right.to);

  for (const item of sortedPeers) {
    const color = peerColor(item.peer.clientId);
    if (item.from < item.to) {
      builder.add(
        item.from,
        item.to,
        Decoration.mark({
          attributes: {
            class: "cm-transform-peer-selection",
            "data-peer": item.peer.name,
            style: `background-color: ${hexWithAlpha(color, "33")}; box-shadow: inset 0 -2px 0 ${color};`,
          },
        }),
      );
    }
    builder.add(
      item.head,
      item.head,
      Decoration.widget({
        widget: new PeerCursorWidget(item.peer.name, color),
        side: 1,
      }),
    );
  }

  return builder.finish();
}

function clampOffset(value: number, docLength: number) {
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(docLength, Math.trunc(value)));
}

function peerColor(clientId: number) {
  const colors = ["#2563eb", "#059669", "#d97706", "#7c3aed", "#0891b2"];
  return colors[Math.abs(clientId) % colors.length];
}

function hexWithAlpha(hex: string, alpha: string) {
  return `${hex}${alpha}`;
}

class PeerCursorWidget extends WidgetType {
  private readonly name: string;
  private readonly color: string;

  constructor(name: string, color: string) {
    super();
    this.name = name;
    this.color = color;
  }

  toDOM() {
    const cursor = document.createElement("span");
    cursor.className = "cm-transform-peer-cursor";
    cursor.dataset.testid = "transform-peer-cursor";
    cursor.title = this.name;
    cursor.style.display = "inline-block";
    cursor.style.height = "1.35em";
    cursor.style.marginLeft = "-1px";
    cursor.style.position = "relative";
    cursor.style.verticalAlign = "text-bottom";
    cursor.style.borderLeft = `2px solid ${this.color}`;

    const label = document.createElement("span");
    label.className = "cm-transform-peer-cursor-label";
    label.textContent = this.name;
    label.style.borderRadius = "2px";
    label.style.color = "white";
    label.style.fontFamily = "Inter, sans-serif";
    label.style.fontSize = "9px";
    label.style.left = "0";
    label.style.lineHeight = "1";
    label.style.padding = "2px 4px";
    label.style.position = "absolute";
    label.style.top = "-1.2em";
    label.style.whiteSpace = "nowrap";
    label.style.backgroundColor = this.color;
    cursor.append(label);
    return cursor;
  }
}
