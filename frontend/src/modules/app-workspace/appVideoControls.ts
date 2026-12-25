// Presentational parts of `@lodge/video`'s VideoPane: the transport bar,
// the scrub bar with its event markers, and the overlay layer. Source text
// concatenated into APP_VIDEO_MODULE_SOURCE (appVideoModule.ts), which owns
// the React imports and the timeline helpers these call.
export const APP_VIDEO_CONTROLS_SOURCE = String.raw`
// Overlays sit on footage, not on app chrome, so their default ignores the
// app theme: a theme's primary is near-black in light mode and vanishes on video.
const OVERLAY_COLOR = "#facc15";

const ICONS = {
  play: "M7 4.5v15l12-7.5z",
  pause: "M6.5 4.5h4v15h-4zM13.5 4.5h4v15h-4z",
  frameBack: "M11 6v12l-8-6zM20 6v12h-2.5V6z",
  frameForward: "M13 6v12l8-6zM4 6v12h2.5V6z",
  previousEvent: "M6 5h2.5v14H6zM19 5v14l-9-7z",
  nextEvent: "M15.5 5H18v14h-2.5zM5 5v14l9-7z",
};

// Apps inherit Lodge's default form-control theme (a min-height and padding
// on every button); the pane's controls pin their own geometry against it.
const controlButton = {
  display: "inline-flex",
  alignItems: "center",
  justifyContent: "center",
  width: 28,
  height: 28,
  minHeight: 0,
  boxSizing: "border-box",
  border: 0,
  borderRadius: 4,
  background: "transparent",
  color: "inherit",
  cursor: "pointer",
  padding: 0,
};

function ControlButton({ label, hint, icon, onClick, disabled = false }) {
  return (
    <button type="button" aria-label={label} title={label + " (" + hint + ")"} onClick={onClick} disabled={disabled} style={controlButton}>
      <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false">
        <path d={icon} fill="currentColor" />
      </svg>
    </button>
  );
}

// Positions depend only on the events and the duration, so the markers do not
// re-render on every frame the playhead moves.
const EventMarkers = memo(function EventMarkers({ events, duration, selectedEventId, onSelect, onHover }) {
  const placed = useMemo(() => {
    const percent = (value) => (duration > 0 ? Math.min(Math.max(value / duration, 0), 1) * 100 : 0);
    return events.map((event) => {
      const left = percent(event.time);
      const end = Number.isFinite(event.end) && event.end > event.time ? event.end : null;
      const text = (event.label ? event.label + " · " : "") + formatVideoClock(event.time);
      return {
        event,
        left,
        width: end === null ? null : Math.max(percent(end) - left, 0.3),
        text,
        label: (event.label || "Event") + " at " + formatVideoClock(event.time),
      };
    });
  }, [events, duration]);
  return placed.map(({ event, left, width, text, label }) => {
    const selected = event.id === selectedEventId;
    return (
      <button
        key={event.id}
        type="button"
        aria-label={label}
        aria-pressed={selected}
        onPointerDown={(pointer) => pointer.stopPropagation()}
        onPointerMove={(pointer) => pointer.stopPropagation()}
        onPointerEnter={() => onHover({ left, text })}
        onClick={() => onSelect(event)}
        style={{
          position: "absolute",
          left: left + "%",
          width: width === null ? 3 : width + "%",
          minWidth: 3,
          minHeight: 0,
          boxSizing: "border-box",
          top: selected ? 2 : 4,
          height: selected ? 14 : 10,
          padding: 0,
          border: 0,
          borderRadius: 1,
          background: event.color || "var(--chart-2, #f59e0b)",
          opacity: selected ? 1 : 0.8,
          boxShadow: selected ? "0 0 0 1px var(--foreground, #fff)" : "none",
          cursor: "pointer",
        }}
      />
    );
  });
});

function OverlayLayer({ overlays, rect }) {
  const shapes = overlays.flatMap((overlay) => overlay.shapes);
  if (!shapes.length) return null;
  return (
    <div aria-hidden="true" style={{ position: "absolute", left: rect.left, top: rect.top, width: rect.width, height: rect.height, pointerEvents: "none" }}>
      <svg viewBox="0 0 1 1" preserveAspectRatio="none" width="100%" height="100%" style={{ position: "absolute", inset: 0, overflow: "visible" }}>
        {shapes.map((shape, index) => {
          const color = shape.color || OVERLAY_COLOR;
          const stroke = { stroke: color, strokeWidth: 2, vectorEffect: "non-scaling-stroke", fill: "none" };
          if (shape.kind === "box") return <rect key={index} x={shape.x} y={shape.y} width={shape.width} height={shape.height} {...stroke} />;
          if (shape.kind === "line") return <line key={index} x1={shape.x1} y1={shape.y1} x2={shape.x2} y2={shape.y2} {...stroke} />;
          if (shape.kind === "polygon" && Array.isArray(shape.points)) {
            return <polygon key={index} points={shape.points.map((point) => point.join(",")).join(" ")} {...stroke} />;
          }
          if (shape.kind === "point") return <circle key={index} cx={shape.x} cy={shape.y} r={0.006} fill={color} stroke="none" />;
          return null;
        })}
      </svg>
      {shapes.map((shape, index) => {
        const anchor = shape.label ? shapeAnchor(shape) : null;
        if (!anchor) return null;
        return (
          <div
            key={index}
            style={{
              position: "absolute",
              left: anchor[0] * 100 + "%",
              top: anchor[1] * 100 + "%",
              transform: "translateY(-100%)",
              padding: "1px 4px",
              font: "11px/1.4 system-ui, sans-serif",
              color: shape.color ? "#fff" : "#111",
              background: shape.color || OVERLAY_COLOR,
              borderRadius: 2,
              whiteSpace: "nowrap",
            }}
          >
            {shape.label}
          </div>
        );
      })}
    </div>
  );
}


// The scrubber seeks at most once per animation frame: a pointer reports
// several moves a frame, and every seek restarts the decoder. Its hover
// tooltip lives here too, so pointer moves re-render only the bar.
function ScrubBar({ time, duration, events, selectedEventId, onSelect, onSeek }) {
  const [hover, setHover] = useState(null);
  const pendingRef = useRef(null);
  const frameRef = useRef(0);
  const onSeekRef = useRef(onSeek);
  onSeekRef.current = onSeek;
  const flush = () => {
    frameRef.current = 0;
    const pending = pendingRef.current;
    pendingRef.current = null;
    if (!pending) return;
    setHover(pending.hover);
    if (pending.seek !== null) onSeekRef.current(pending.seek);
  };
  const cancelFrame = () => {
    if (frameRef.current) cancelAnimationFrame(frameRef.current);
    frameRef.current = 0;
  };
  useEffect(() => cancelFrame, []);
  const fractionAt = (event) => {
    const bar = event.currentTarget.getBoundingClientRect();
    return bar.width > 0 ? Math.min(Math.max((event.clientX - bar.left) / bar.width, 0), 1) : 0;
  };
  const percent = duration > 0 ? Math.min(Math.max(time / duration, 0), 1) * 100 : 0;
  return (
    <div
      role="slider"
      aria-label="Playback position"
      aria-valuemin={0}
      aria-valuemax={Math.round(duration)}
      aria-valuenow={Math.round(time)}
      aria-valuetext={formatVideoClock(time)}
      onPointerDown={(event) => {
        event.currentTarget.setPointerCapture(event.pointerId);
        cancelFrame();
        pendingRef.current = null;
        onSeek(fractionAt(event) * duration);
      }}
      onPointerMove={(event) => {
        const fraction = fractionAt(event);
        const earlier = pendingRef.current;
        pendingRef.current = {
          hover: { left: fraction * 100, text: formatVideoClock(fraction * duration) },
          seek: event.buttons === 1 ? fraction * duration : earlier ? earlier.seek : null,
        };
        if (!frameRef.current) frameRef.current = requestAnimationFrame(flush);
      }}
      onPointerUp={() => {
        cancelFrame();
        flush();
      }}
      onPointerLeave={() => {
        cancelFrame();
        flush();
        setHover(null);
      }}
      style={{ position: "relative", height: 18, cursor: "pointer", touchAction: "none" }}
    >
      <div style={{ position: "absolute", left: 0, right: 0, top: 8, height: 3, borderRadius: 2, background: "var(--muted, #333)" }} />
      <div style={{ position: "absolute", left: 0, width: percent + "%", top: 8, height: 3, borderRadius: 2, background: "var(--primary, #3b82f6)" }} />
      <EventMarkers events={events} duration={duration} selectedEventId={selectedEventId} onSelect={onSelect} onHover={setHover} />
      {hover ? (
        <div role="tooltip" style={{ position: "absolute", bottom: 20, left: hover.left + "%", transform: "translateX(-50%)", padding: "2px 6px", borderRadius: 4, background: "var(--popover, #000)", color: "var(--popover-foreground, #fff)", border: "1px solid var(--border, #333)", whiteSpace: "nowrap", pointerEvents: "none", zIndex: 1 }}>
          {hover.text}
        </div>
      ) : null}
    </div>
  );
}

function TransportBar({ hasEvents, paused, time, duration, fps, fpsSource, rate, playbackRates, onJumpEvent, onStepFrames, onTogglePlay, onRate }) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 2, minWidth: 0 }}>
      <ControlButton label="Previous event" hint="[" icon={ICONS.previousEvent} onClick={() => onJumpEvent(-1)} disabled={!hasEvents} />
      <ControlButton label="Back one frame" hint="," icon={ICONS.frameBack} onClick={() => onStepFrames(-1)} />
      <ControlButton label={paused ? "Play" : "Pause"} hint="Space" icon={paused ? ICONS.play : ICONS.pause} onClick={onTogglePlay} />
      <ControlButton label="Forward one frame" hint="." icon={ICONS.frameForward} onClick={() => onStepFrames(1)} />
      <ControlButton label="Next event" hint="]" icon={ICONS.nextEvent} onClick={() => onJumpEvent(1)} disabled={!hasEvents} />
      <span style={{ marginLeft: 6, fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" }}>
        {formatVideoClock(time)} / {formatVideoClock(duration)}
      </span>
      <span title={fpsSource === "assumed" ? "Frame rate assumed until the video plays" : fps + " fps"} style={{ marginLeft: 8, color: "var(--muted-foreground, #999)", fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
        frame {frameAt(time, fps)}
      </span>
      <select
        aria-label="Playback speed"
        value={rate}
        onChange={(event) => onRate(Number(event.target.value))}
        style={{ marginLeft: "auto", height: 24, font: "inherit", color: "inherit", background: "transparent", border: "1px solid var(--border, #333)", borderRadius: 4 }}
      >
        {playbackRates.map((value) => (
          <option key={value} value={value}>{value}x</option>
        ))}
      </select>
    </div>
  );
}
`;
