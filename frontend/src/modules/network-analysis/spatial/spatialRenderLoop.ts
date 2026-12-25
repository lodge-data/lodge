export interface SpatialRenderLoop {
  invalidate: (shadows?: boolean) => void;
  dispose: () => void;
}

export function createSpatialRenderLoop({
  requestFrame,
  cancelFrame,
  update,
  render,
  requestShadowUpdate,
}: {
  requestFrame: (callback: FrameRequestCallback) => number;
  cancelFrame: (frame: number) => void;
  update: () => boolean;
  render: () => void;
  requestShadowUpdate: () => void;
}): SpatialRenderLoop {
  let disposed = false;
  let pendingFrame: number | null = null;

  const invalidate = (shadows = false) => {
    if (disposed) return;
    if (shadows) requestShadowUpdate();
    if (pendingFrame !== null) return;
    pendingFrame = requestFrame(tick);
  };
  const tick: FrameRequestCallback = () => {
    pendingFrame = null;
    if (disposed) return;
    const settling = update();
    render();
    if (settling) invalidate();
  };

  return {
    invalidate,
    dispose: () => {
      disposed = true;
      if (pendingFrame !== null) cancelFrame(pendingFrame);
      pendingFrame = null;
    },
  };
}
