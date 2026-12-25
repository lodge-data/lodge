import { useI18n } from "@/lib/i18n";

// Nodes, ports, and paths share coordinates so connections stay attached on resize.
const NODES = [
  { x: 32, y: 94 },
  { x: 300, y: 94 },
  { x: 568, y: 30 },
  { x: 568, y: 158 },
];

export function WorkflowAutomationLoadingSkeleton() {
  const { t: i18nT } = useI18n();
  return (
    <div
      className="relative flex h-[560px] max-h-full min-h-60 w-full min-w-0 items-center justify-center overflow-hidden rounded-md border border-border bg-background"
      role="status"
      aria-busy="true"
      aria-label={i18nT("Loading pipeline")}
      data-testid="workflow-automation-loading-skeleton"
    >
      <div
        aria-hidden="true"
        className="absolute inset-0 bg-[radial-gradient(circle,var(--border)_1px,transparent_1px)] [background-size:20px_20px] opacity-30"
      />
      <svg
        aria-hidden="true"
        viewBox="0 0 760 268"
        className="relative mx-4 w-full max-w-[880px] text-border motion-safe:animate-pulse"
      >
        <g fill="none" stroke="currentColor" strokeWidth="2">
          <path d="M192 134 H300" />
          <path d="M460 134 H500 Q512 134 512 122 V82 Q512 70 524 70 H568" />
          <path d="M460 134 H500 Q512 134 512 146 V186 Q512 198 524 198 H568" />
        </g>
        {NODES.map(({ x, y }, index) => (
          <g key={x + y} transform={`translate(${x} ${y})`}>
            <rect
              width="160"
              height="80"
              rx="5"
              className="fill-card stroke-border"
            />
            <path d="M0 32 H160" stroke="currentColor" />
            <rect
              x="12"
              y="11"
              width="70"
              height="9"
              rx="2"
              className="fill-muted"
            />
            <rect
              x="12"
              y="45"
              width="112"
              height="6"
              rx="2"
              className="fill-muted"
            />
            <rect
              x="12"
              y="59"
              width="80"
              height="6"
              rx="2"
              className="fill-muted"
            />
            {index > 0 && (
              <circle
                cx="0"
                cy="40"
                r="4"
                className="fill-background stroke-border"
                strokeWidth="2"
              />
            )}
            {index < 2 && (
              <circle
                cx="160"
                cy="40"
                r="4"
                className="fill-background stroke-border"
                strokeWidth="2"
              />
            )}
          </g>
        ))}
      </svg>
      <span className="absolute bottom-4 text-xs text-muted-foreground">
        {i18nT("Loading pipeline")}
      </span>
    </div>
  );
}
