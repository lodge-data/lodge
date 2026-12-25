export interface BulkMutationSummary {
  succeeded: number;
  failed: number;
  firstError: string | null;
}

/** Run independent asset writes in small batches and report settled progress. */
export async function runBulkAssetMutations<T>(
  items: readonly T[],
  perform: (item: T) => Promise<unknown>,
  onProgress: (completed: number) => void,
  concurrency = 4,
): Promise<BulkMutationSummary> {
  if (!Number.isInteger(concurrency) || concurrency < 1) {
    throw new RangeError();
  }
  let succeeded = 0;
  let failed = 0;
  let firstError: string | null = null;

  for (let index = 0; index < items.length; index += concurrency) {
    const results = await Promise.allSettled(
      items
        .slice(index, index + concurrency)
        .map((item) => Promise.resolve().then(() => perform(item))),
    );
    for (const result of results) {
      if (result.status === "fulfilled") {
        succeeded += 1;
      } else {
        failed += 1;
        if (firstError === null && result.reason instanceof Error) {
          firstError = result.reason.message;
        }
      }
    }
    onProgress(succeeded + failed);
  }

  return { succeeded, failed, firstError };
}
