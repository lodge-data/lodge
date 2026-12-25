import { describe, expect, it, vi } from "vitest";

import { LatestRequestGate } from "./latestRequestGate";

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((next) => {
    resolve = next;
  });
  return { promise, resolve };
}

describe("LatestRequestGate", () => {
  it("does not let an older sign-in read overwrite a newer locale selection", async () => {
    const gate = new LatestRequestGate();
    const oldRead = deferred<string>();
    const selectedWrite = deferred<string>();
    const applyOldRead = vi.fn();
    const applySelectedWrite = vi.fn();

    const readPromise = gate.run(() => oldRead.promise, applyOldRead);
    const writePromise = gate.run(
      () => selectedWrite.promise,
      applySelectedWrite,
    );

    selectedWrite.resolve("zh-TW");
    await writePromise;
    oldRead.resolve("en");
    await readPromise;

    expect(applySelectedWrite).toHaveBeenCalledWith("zh-TW");
    expect(applyOldRead).not.toHaveBeenCalled();
  });

  it("ignores an authentication response after sign-out invalidates it", async () => {
    const gate = new LatestRequestGate();
    const request = deferred<string>();
    const apply = vi.fn();
    const promise = gate.run(() => request.promise, apply);

    gate.invalidate();
    request.resolve("ru");
    await promise;

    expect(apply).not.toHaveBeenCalled();
  });
});
