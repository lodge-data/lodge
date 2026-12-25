import videoTimelineSource from "./appVideoTimeline.ts?raw";
import videoFrameCacheSource from "./appVideoFrameCache.ts?raw";
import videoStoryboardSource from "./appVideoStoryboard.ts?raw";
import { APP_VIDEO_CONTROLS_SOURCE } from "./appVideoControls";

// `@lodge/video` for App Workspace apps: a review-grade player for one
// project audio or video file. It plays from a playback capability URL, which
// the sandbox's media-src permits and nothing else on the Lodge origin
// satisfies, so the frame never holds a session.
export const APP_VIDEO_MODULE_SOURCE = `${videoTimelineSource}\n${videoFrameCacheSource}\n${videoStoryboardSource}\n${APP_VIDEO_CONTROLS_SOURCE}\n${String.raw`
import React, {
  forwardRef,
  memo,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from "react";
import { getMediaUrl, getVideo, getVideoStoryboard, getVideoStoryboardSheet } from "@lodge/sdk";

// Re-mint this long before the URL expires so a long review never stalls.
const REFRESH_MARGIN_MS = 10 * 60 * 1000;
const FRAME_SAMPLE_LIMIT = 90;
const NO_ITEMS = [];
const DEFAULT_RATES = [0.25, 0.5, 1, 1.5, 2];

// Seconds between the moment a picture shows and a target; a picture whose
// moment is unknown is infinitely far, so anything known is preferred to it.
function pictureGap(pictured, target) {
  return pictured === null ? Infinity : Math.abs(pictured - target);
}

// A refused play() (autoplay policy, a pause racing the play) leaves the video
// paused, which the controls already show; it is not a playback failure.
function playQuietly(video) {
  void video.play().catch(() => undefined);
}

/**
 * One audio or video file from this project, built for review work.
 *
 * Give fileId (any audio/video file) or videoId (a registered video; its
 * source file plays). Time everywhere is seconds on the video's own clock.
 *
 * events: [{ id, time, end?, label?, color? }] become markers on the scrubber;
 * clicking one, or [ and ], seeks to it and calls onEventSelect(event).
 * selectedEventId highlights one.
 *
 * overlays: [{ time, end?, shapes }] draw over the picture on the frame
 * containing time (or every frame through end). Shapes use 0..1 coordinates
 * of the video frame: { kind: "box", x, y, width, height }, { kind: "line",
 * x1, y1, x2, y2 }, { kind: "point", x, y }, { kind: "polygon", points:
 * [[x, y]] }, each with optional label and color.
 *
 * fps pins the frame rate. Without it the pane measures the rate while the
 * video plays and assumes 30 until then; frame stepping is exact once known.
 *
 * seekTo seeks whenever its value changes. onFrame(state) fires for every
 * frame shown, playing or after a seek, with { time, frame, fps, fpsSource:
 * "prop" | "measured" | "assumed", duration, paused, playbackRate, width,
 * height }. onReady(state) fires once metadata loads; onError(error) when the
 * file cannot be played.
 *
 * Keyboard, while the pane has focus: Space or K play/pause, Left/Right or
 * , and . one frame, Shift+Left/Right one second, J/L five seconds, [ and ]
 * previous/next event, Home/End.
 *
 * The forwarded ref exposes { seek(time), seekFrame(frame), stepFrames(n),
 * play(), pause(), getState() }.
 */
export const VideoPane = forwardRef(function VideoPane(
  {
    fileId,
    videoId,
    seekTo,
    events = NO_ITEMS,
    selectedEventId = null,
    overlays = NO_ITEMS,
    fps: fpsProp,
    autoPlay = false,
    muted = false,
    controls = true,
    keyboard = true,
    playbackRates = DEFAULT_RATES,
    onFrame,
    onEventSelect,
    onReady,
    onError,
    className,
    style,
  },
  forwardedRef,
) {
  const videoRef = useRef(null);
  const stageRef = useRef(null);
  const previewRef = useRef(null);
  const previewTimeRef = useRef(null);
  // What the viewer sees while paused: the moment pictured on the preview
  // canvas while it is up, and the moment of the last frame the video element
  // decoded underneath it. A scrub keeps whichever is nearest its target.
  const canvasTimeRef = useRef(null);
  const elementTimeRef = useRef(null);
  const frameCacheRef = useRef(null);
  const storyboardRef = useRef(null);
  const resumeRef = useRef(null);
  const retriedRef = useRef(false);
  const samplesRef = useRef([]);
  const pendingSeekRef = useRef(null);
  const issuedSeekRef = useRef(null);
  const callbacksRef = useRef({});
  callbacksRef.current = { onFrame, onEventSelect, onReady, onError };
  const [playFileId, setPlayFileId] = useState(null);
  const [source, setSource] = useState(null);
  const [failure, setFailure] = useState(null);
  const [mintCount, setMintCount] = useState(0);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [paused, setPaused] = useState(true);
  const [rate, setRate] = useState(1);
  const [size, setSize] = useState({ width: 0, height: 0 });
  const [stage, setStage] = useState({ width: 0, height: 0 });
  const [measuredFps, setMeasuredFps] = useState(null);

  const fpsSource = validFrameRate(fpsProp) ? "prop" : measuredFps ? "measured" : "assumed";
  const fps = { prop: fpsProp, measured: measuredFps, assumed: ASSUMED_FRAME_RATE }[fpsSource];
  // The frame callback runs outside React's render; it reads the current rate
  // here instead of re-registering every time the rate becomes known.
  const rateRef = useRef({ fps, fpsSource });
  rateRef.current = { fps, fpsSource };
  const sortedEvents = useMemo(() => sortEvents(Array.isArray(events) ? events : NO_ITEMS), [events]);
  const overlayIndex = useMemo(
    () => indexOverlays(Array.isArray(overlays) ? overlays : NO_ITEMS),
    [overlays],
  );

  // The preview canvas shows a decoded frame or a storyboard tile while a
  // seek is in flight; the exact frame, playback, or a failure retires it.
  const hidePreview = useCallback(() => {
    frameCacheRef.current?.hide(); storyboardRef.current?.cancel(); previewTimeRef.current = null; canvasTimeRef.current = null;
  }, []);
  // A frame the element decoded retires the preview once it is the exact
  // frame the preview stands in for, or nearer that target than the preview's picture.
  const elementBeatsPreview = useCallback((mediaTime) => {
    const target = previewTimeRef.current;
    return target === null
      || frameAt(mediaTime, rateRef.current.fps) === frameAt(target, rateRef.current.fps)
      || pictureGap(mediaTime, target) < pictureGap(canvasTimeRef.current, target);
  }, []);
  const fail = useCallback((error) => {
    frameCacheRef.current?.clear(); hidePreview();
    setFailure(error && error.message ? error.message : String(error));
    if (callbacksRef.current.onError) callbacksRef.current.onError(error);
  }, [hidePreview]);

  // A fresh URL for the same file. The place is read now, while the old
  // source is still loaded: assigning src resets the element.
  const remint = useCallback(() => {
    const video = videoRef.current;
    if (video && video.readyState > 0) {
      resumeRef.current = { time: video.currentTime, paused: video.paused };
    }
    setMintCount((count) => count + 1);
  }, []);

  // Which file plays. A video id resolves once; re-mints reuse the answer.
  useEffect(() => {
    let cancelled = false;
    setPlayFileId(null);
    setFailure(null);
    if (fileId) {
      setPlayFileId(fileId);
    } else if (videoId) {
      getVideo(videoId).then(
        (video) => !cancelled && setPlayFileId(video.source_file_id),
        (error) => !cancelled && fail(error),
      );
    } else {
      fail(new Error("VideoPane needs fileId or videoId."));
    }
    return () => {
      cancelled = true;
    };
  }, [fileId, videoId, fail]);

  // Mint a playback URL, and re-mint shortly before it expires.
  useEffect(() => {
    if (!playFileId) return undefined;
    let cancelled = false;
    let timer = null;
    getMediaUrl(playFileId).then(
      (minted) => {
        if (cancelled) return;
        setFailure(null);
        setSource({ ...minted, fileId: playFileId });
        const wait = Date.parse(minted.expiresAt) - Date.now() - REFRESH_MARGIN_MS;
        timer = setTimeout(remint, Math.max(wait, 60_000));
      },
      (error) => !cancelled && fail(error),
    );
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [playFileId, mintCount, fail, remint]);

  // Keyframe tiles for instant scrubbing, read once per file. Without a
  // storyboard (none yet, or none possible) seeks behave exactly as before.
  useEffect(() => {
    if (!playFileId) return undefined;
    const board = createVideoStoryboard({ getVideoStoryboard, getVideoStoryboardSheet });
    storyboardRef.current = board;
    board.load(playFileId);
    return () => { board.dispose(); if (storyboardRef.current === board) storyboardRef.current = null; };
  }, [playFileId]);

  const emit = useCallback((mediaTime) => {
    const video = videoRef.current;
    if (!video) return;
    setTime(mediaTime);
    storyboardRef.current?.setPosition(mediaTime);
    const handler = callbacksRef.current.onFrame;
    if (!handler) return;
    const { fps: rateNow, fpsSource: sourceNow } = rateRef.current;
    handler({
      time: mediaTime,
      frame: frameAt(mediaTime, rateNow),
      fps: rateNow,
      fpsSource: sourceNow,
      duration: video.duration || 0,
      paused: video.paused,
      playbackRate: video.playbackRate,
      width: video.videoWidth,
      height: video.videoHeight,
    });
  }, []);

  useEffect(() => {
    const video = videoRef.current;
    const canvas = previewRef.current;
    if (!video || !canvas || source?.fileId !== playFileId) return undefined;
    const cache = createVideoFrameCache(video, canvas, frameAt);
    frameCacheRef.current = cache;
    pendingSeekRef.current = null; issuedSeekRef.current = null; previewTimeRef.current = null;
    canvasTimeRef.current = null; elementTimeRef.current = null;
    return () => { cache.clear(); frameCacheRef.current = null; previewTimeRef.current = null; canvasTimeRef.current = null; };
  }, [source, playFileId]);

  // Every presented frame: requestVideoFrameCallback reports the exact
  // presentation time of the frame on screen, which currentTime does not.
  // A settled seek is reported from "seeked" in every engine: WebKit skips
  // the frame callback for the last of several quick seeks while paused, which
  // would leave onFrame naming a frame the viewer has already stepped past.
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return undefined;
    const onSeeked = () => {
      const landed = video.currentTime;
      const pending = pendingSeekRef.current;
      elementTimeRef.current = landed;
      // A paused scrub keeps one decode in flight and only its newest target.
      if (pending !== null && frameAt(issuedSeekRef.current ?? landed, rateRef.current.fps) !== frameAt(pending, rateRef.current.fps)) {
        if (previewTimeRef.current !== null && elementBeatsPreview(landed)) hidePreview();
        if (previewTimeRef.current === null) emit(landed);
        issuedSeekRef.current = pending;
        video.currentTime = pending;
        return;
      }
      if (!video.seeking) { pendingSeekRef.current = null; issuedSeekRef.current = null; }
      frameCacheRef.current?.capture(landed, rateRef.current.fps);
      hidePreview();
      emit(landed);
    };
    video.addEventListener("seeked", onSeeked);
    if (typeof video.requestVideoFrameCallback === "function") {
      let handle = 0;
      const onVideoFrame = (_now, metadata) => {
        if (rateRef.current.fpsSource === "assumed") {
          const samples = samplesRef.current;
          samples.push([metadata.mediaTime, metadata.presentedFrames]);
          if (samples.length > FRAME_SAMPLE_LIMIT) samples.shift();
          const estimate = estimateFrameRate(samples);
          if (estimate) setMeasuredFps(estimate);
        }
        frameCacheRef.current?.capture(metadata.mediaTime, rateRef.current.fps);
        elementTimeRef.current = metadata.mediaTime;
        if (elementBeatsPreview(metadata.mediaTime)) {
          hidePreview();
          emit(metadata.mediaTime);
        }
        handle = video.requestVideoFrameCallback(onVideoFrame);
      };
      handle = video.requestVideoFrameCallback(onVideoFrame);
      return () => {
        video.removeEventListener("seeked", onSeeked);
        video.cancelVideoFrameCallback(handle);
      };
    }
    const onTime = () => {
      if (!video.seeking) elementTimeRef.current = video.currentTime;
      if (previewTimeRef.current === null) emit(video.currentTime);
    };
    video.addEventListener("timeupdate", onTime);
    return () => {
      video.removeEventListener("seeked", onSeeked);
      video.removeEventListener("timeupdate", onTime);
    };
  }, [emit, hidePreview, elementBeatsPreview, source]);

  useEffect(() => {
    const stageElement = stageRef.current;
    if (!stageElement) return undefined;
    const observer = new ResizeObserver(([entry]) => {
      setStage({ width: entry.contentRect.width, height: entry.contentRect.height });
    });
    observer.observe(stageElement);
    return () => observer.disconnect();
  }, []);

  // While a seek is in flight some engines (WebKit) still report the old
  // currentTime, so a second key press would step from a stale position.
  // Relative moves start from the pending target until the seek lands.
  const position = useCallback(() => {
    const video = videoRef.current;
    if (!video) return 0;
    return video.seeking && pendingSeekRef.current !== null ? pendingSeekRef.current : video.currentTime;
  }, []);
  // A paused seek with no decoded frame shows a keyframe tile, but only one
  // nearer the target than the picture already on screen (within seconds):
  // in a zoomed timeline the tile at or before the target can be a second
  // or more behind a sharp frame the viewer is already looking at.
  // Every tile drawn, now or when its exact sheet decodes, records its moment.
  const recordTile = useCallback((moment) => { canvasTimeRef.current = moment; }, []);
  const showStoryboard = useCallback(
    (target, within) => {
      const canvas = previewRef.current;
      if (!canvas || !storyboardRef.current?.draw(canvas, target, fps, { within, onPaint: recordTile })) return false;
      canvas.style.display = "block";
      return true;
    },
    [fps, recordTile],
  );
  const seek = useCallback(
    (target) => {
      const video = videoRef.current;
      if (!video || !Number.isFinite(target)) return;
      const clamped = clampTime(target, fps, video.duration);
      // A tile still decoding for an earlier target must not paint over this one.
      storyboardRef.current?.cancel();
      // The moment the preview canvas will picture, or null to show the element.
      // canvasTimeRef is null whenever the preview is hidden.
      let standIn = null;
      if (frameCacheRef.current?.show(clamped, fps)) {
        standIn = clamped;
      } else if (video.paused) {
        const kept = canvasTimeRef.current;
        const keptGap = pictureGap(kept, clamped);
        const elementGap = pictureGap(elementTimeRef.current, clamped);
        if (showStoryboard(clamped, Math.min(elementGap, keptGap))) standIn = canvasTimeRef.current;
        else if (keptGap < elementGap) standIn = kept;
      }
      if (standIn === null) hidePreview();
      previewTimeRef.current = standIn === null ? null : clamped;
      canvasTimeRef.current = standIn;
      pendingSeekRef.current = clamped;
      if (standIn !== null) emit(clamped);
      if (!video.paused || !video.seeking) { issuedSeekRef.current = clamped; video.currentTime = clamped; }
      setTime(clamped);
    },
    [fps, emit, hidePreview, showStoryboard],
  );
  const stepFrames = useCallback(
    (frames) => {
      const video = videoRef.current;
      if (!video) return;
      video.pause();
      seek(stepTime(position(), frames, fps, video.duration));
    },
    [fps, seek, position],
  );
  const togglePlay = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    if (video.paused) playQuietly(video);
    else video.pause();
  }, []);
  const selectEvent = useCallback(
    (event) => {
      if (!event) return;
      seek(event.time);
      if (callbacksRef.current.onEventSelect) callbacksRef.current.onEventSelect(event);
    },
    [seek],
  );
  const jumpEvent = useCallback(
    (direction) => {
      const video = videoRef.current;
      if (!video) return;
      selectEvent(adjacentEvent(sortedEvents, position(), direction, 0.5 / fps));
    },
    [fps, selectEvent, sortedEvents, position],
  );

  const appliedSeekRef = useRef(null);
  useEffect(() => {
    if (typeof seekTo !== "number" || !Number.isFinite(seekTo)) return;
    // Applied once the element exists, and then once per distinct value.
    if (!videoRef.current || appliedSeekRef.current === seekTo) return;
    appliedSeekRef.current = seekTo;
    seek(seekTo);
  }, [seekTo, seek, source]);

  useImperativeHandle(
    forwardedRef,
    () => ({
      seek,
      seekFrame: (frame) => seek(timeOfFrame(frame, fps, videoRef.current?.duration ?? 0)),
      stepFrames,
      play: () => videoRef.current && playQuietly(videoRef.current),
      pause: () => videoRef.current?.pause(),
      getState: () => {
        const video = videoRef.current;
        const current = video ? video.currentTime : 0;
        return {
          time: current,
          frame: frameAt(current, fps),
          fps,
          fpsSource,
          duration: video?.duration || 0,
          paused: video ? video.paused : true,
          playbackRate: video ? video.playbackRate : 1,
          width: video?.videoWidth ?? 0,
          height: video?.videoHeight ?? 0,
        };
      },
    }),
    [seek, stepFrames, fps, fpsSource],
  );

  const onKeyDown = (event) => {
    const video = videoRef.current;
    if (!keyboard || !video || event.metaKey || event.ctrlKey || event.altKey) return;
    const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
    switch (key) {
      case " ":
      case "k":
        togglePlay();
        break;
      case "ArrowLeft":
        if (event.shiftKey) seek(position() - 1);
        else stepFrames(-1);
        break;
      case "ArrowRight":
        if (event.shiftKey) seek(position() + 1);
        else stepFrames(1);
        break;
      case ",":
        stepFrames(-1);
        break;
      case ".":
        stepFrames(1);
        break;
      case "j":
        seek(position() - 5);
        break;
      case "l":
        seek(position() + 5);
        break;
      case "[":
        jumpEvent(-1);
        break;
      case "]":
        jumpEvent(1);
        break;
      case "Home":
        seek(0);
        break;
      case "End":
        seek(video.duration);
        break;
      default:
        return;
    }
    event.preventDefault();
  };

  const onLoadedMetadata = () => {
    const video = videoRef.current;
    if (!video) return;
    retriedRef.current = false;
    setSize({ width: video.videoWidth, height: video.videoHeight });
    const resume = resumeRef.current;
    resumeRef.current = null;
    if (resume) {
      video.currentTime = resume.time;
      if (!resume.paused) playQuietly(video);
      return;
    }
    if (callbacksRef.current.onReady) {
      callbacksRef.current.onReady({
        duration: video.duration || 0,
        width: video.videoWidth,
        height: video.videoHeight,
        fps,
        fpsSource,
      });
    }
  };

  // An expired or interrupted URL is re-minted once; a second failure is real.
  const onMediaError = () => {
    frameCacheRef.current?.clear(); hidePreview();
    const video = videoRef.current;
    if (!retriedRef.current) {
      retriedRef.current = true;
      remint();
      return;
    }
    const code = video && video.error ? video.error.code : 0;
    fail(new Error(code === 4 ? "This file's format cannot be played here." : "The video could not be loaded."));
  };

  const visible = overlaysAt(overlayIndex, time, fps);

  return (
    <div
      className={className}
      tabIndex={0}
      onKeyDown={onKeyDown}
      data-lodge-video-pane=""
      style={{
        display: "flex",
        flexDirection: "column",
        minHeight: 240,
        minWidth: 0,
        background: "var(--card, #111)",
        color: "var(--foreground, #eee)",
        border: "1px solid var(--border, #333)",
        borderRadius: 6,
        overflow: "hidden",
        outlineOffset: -2,
        ...style,
      }}
    >
      <div ref={stageRef} style={{ position: "relative", flex: "1 1 auto", minHeight: 0, background: "#000" }}>
        {source ? (
          <video
            ref={videoRef}
            src={source.url}
            preload="auto"
            playsInline
            muted={muted}
            autoPlay={autoPlay}
            onLoadedMetadata={onLoadedMetadata}
            onPlay={() => { hidePreview(); setPaused(false); }}
            onPause={() => setPaused(true)}
            onDurationChange={(event) => setDuration(event.currentTarget.duration || 0)}
            onRateChange={(event) => setRate(event.currentTarget.playbackRate)}
            onError={onMediaError}
            onClick={togglePlay}
            style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "contain" }}
          />
        ) : null}
        <canvas ref={previewRef} aria-hidden="true" style={{ display: "none", position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "contain", pointerEvents: "none" }} />
        {visible.length ? (
          <OverlayLayer overlays={visible} rect={containedRect(stage.width, stage.height, size.width, size.height)} />
        ) : null}
        {failure ? (
          <div role="alert" style={{ position: "absolute", inset: 0, display: "grid", placeItems: "center", padding: 16, font: "13px system-ui, sans-serif", color: "#fff", textAlign: "center" }}>
            {failure}
          </div>
        ) : !source ? (
          <div style={{ position: "absolute", inset: 0, display: "grid", placeItems: "center", font: "12px system-ui, sans-serif", color: "#aaa" }}>
            Loading video
          </div>
        ) : null}
      </div>
      {controls ? (
        <div style={{ flex: "0 0 auto", padding: "6px 8px 4px", font: "12px/1.3 system-ui, sans-serif" }}>
          <ScrubBar time={time} duration={duration} events={sortedEvents} selectedEventId={selectedEventId} onSelect={selectEvent} onSeek={seek} />
          <TransportBar
            hasEvents={sortedEvents.length > 0}
            paused={paused}
            time={time}
            duration={duration}
            fps={fps}
            fpsSource={fpsSource}
            rate={rate}
            playbackRates={playbackRates}
            onJumpEvent={jumpEvent}
            onStepFrames={stepFrames}
            onTogglePlay={togglePlay}
            onRate={(value) => {
              const video = videoRef.current;
              if (!video) return;
              // The default survives a re-minted source; the current rate does not.
              video.defaultPlaybackRate = value;
              video.playbackRate = value;
            }}
          />
        </div>
      ) : null}
    </div>
  );
});
`}`;
