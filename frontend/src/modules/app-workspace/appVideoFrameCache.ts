// Only previously decoded frames are cached. This cache never fetches media,
// exports pixels, or survives the current playback source's lifetime.
export function createVideoFrameCache(video: HTMLVideoElement, display: HTMLCanvasElement, frameOf: (time: number, fps: number) => number) {
  const frames = new Map<string, HTMLCanvasElement>();
  const limit = 16;
  let active = true;
  const hide = () => { display.style.display = "none"; };
  const release = (canvas: HTMLCanvasElement) => { canvas.width = 0; canvas.height = 0; };
  const key = (time: number, fps: number) => `${fps}:${frameOf(time, fps)}`;
  const draw = (canvas: HTMLCanvasElement, image: CanvasImageSource) => {
    const context = canvas.getContext("2d", { alpha: false });
    if (!context) return false;
    try {
      context.drawImage(image, 0, 0, canvas.width, canvas.height);
      return true;
    } catch (error) {
      if (error instanceof DOMException && (error.name === "InvalidStateError" || error.name === "SecurityError")) return false;
      throw error;
    }
  };
  return {
    hide,
    capture(time: number, fps: number) {
      if (!active || !video.paused || video.seeking || video.readyState < 2 || !video.videoWidth || !video.videoHeight) return;
      const id = key(time, fps);
      if (frames.has(id)) return;
      const scale = Math.min(1, 640 / video.videoWidth, 360 / video.videoHeight);
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
      canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
      if (!draw(canvas, video)) { release(canvas); return; }
      frames.set(id, canvas);
      if (frames.size > limit) {
        const oldest = frames.keys().next().value!;
        release(frames.get(oldest)!); frames.delete(oldest);
      }
    },
    show(time: number, fps: number) {
      const id = key(time, fps);
      const canvas = frames.get(id);
      // Nothing to show leaves the display alone: the caller decides whether
      // the picture already on it is still the best one, and hides it if not.
      if (!active || !video.paused || !canvas) return false;
      display.width = canvas.width; display.height = canvas.height;
      if (!draw(display, canvas)) { hide(); return false; }
      frames.delete(id); frames.set(id, canvas);
      display.style.display = "block";
      return true;
    },
    clear() {
      active = false; hide(); frames.forEach(release); frames.clear(); release(display);
    },
  };
}
