interface BinaryGpuSelectionChromeProps {
  lassoPath: string | null;
  selectionPath: string | null;
}

export function BinaryGpuSelectionChrome({
  lassoPath,
  selectionPath,
}: BinaryGpuSelectionChromeProps) {
  if (!lassoPath && !selectionPath) {
    return null;
  }

  return (
    <svg
      aria-hidden="true"
      className="pointer-events-none absolute inset-0 z-10 h-full w-full"
      data-testid="network-lasso-chrome"
    >
      {selectionPath ? (
        <path
          d={selectionPath}
          fill="rgba(34, 211, 238, 0.10)"
          stroke="rgba(103, 232, 249, 0.95)"
          strokeDasharray="5 4"
          strokeWidth={1.5}
        />
      ) : null}
      {lassoPath ? (
        <path
          d={lassoPath}
          fill="rgba(34, 211, 238, 0.12)"
          stroke="rgba(103, 232, 249, 0.95)"
          strokeWidth={1.5}
        />
      ) : null}
    </svg>
  );
}
