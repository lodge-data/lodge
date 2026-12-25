import { Button } from "@/components/ui/button";

export function ResolutionDecisionPaging({
  offset,
  count,
  loading,
  onOffset,
}: {
  offset: number;
  count: number;
  loading: boolean;
  onOffset: (offset: number) => void;
}) {
  return (
    <div className="flex shrink-0 items-center gap-2 border-t px-3 py-2 text-xs">
      <span>
        {count ? `${offset + 1}–${offset + count} shown` : "No rows shown"}
      </span>
      <Button
        size="sm"
        variant="ghost"
        disabled={loading || offset === 0}
        onClick={() => onOffset(Math.max(0, offset - 50))}
      >
        Previous
      </Button>
      <Button
        size="sm"
        variant="ghost"
        disabled={loading || count < 50}
        onClick={() => onOffset(offset + 50)}
      >
        Next
      </Button>
    </div>
  );
}
