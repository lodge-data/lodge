import { lazy, Suspense, type ComponentProps } from "react";

const BulkActionBar = lazy(() =>
  import("@/modules/workspace/BulkActionBar").then((module) => ({
    default: module.BulkActionBar,
  })),
);

type BulkActionBarProps = ComponentProps<typeof BulkActionBar>;

export function LazyBulkActionBar(props: BulkActionBarProps) {
  return (
    <Suspense fallback={null}>
      <BulkActionBar {...props} />
    </Suspense>
  );
}
