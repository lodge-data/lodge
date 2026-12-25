import { defineSourceText } from "@/lib/i18n";
import { RemoteModuleBudget } from "./appCompilerModel";

export class RemoteFetchLimiter {
  private active = 0;
  private readonly waiting: Array<() => void> = [];
  private readonly limit: number;

  constructor(limit: number) {
    this.limit = limit;
  }

  async run<T>(operation: () => Promise<T>): Promise<T> {
    if (this.active >= this.limit) {
      await new Promise<void>((resolve) => this.waiting.push(resolve));
    }
    this.active += 1;
    try {
      return await operation();
    } finally {
      this.active -= 1;
      this.waiting.shift()?.();
    }
  }
}

export async function readBoundedRemoteText({
  response,
  url,
  maxModuleBytes,
  budget,
}: {
  response: Response;
  url: string;
  maxModuleBytes: number;
  budget: RemoteModuleBudget;
}): Promise<{ contents: string; bytes: number }> {
  if (!response.body) {
    budget.add(url, 0);
    return { contents: "", bytes: 0 };
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  const parts: string[] = [];
  let bytes = 0;
  try {
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) break;
      bytes += chunk.value.byteLength;
      if (bytes > maxModuleBytes) {
        throw new Error(defineSourceText("Dependency module is too large: {value0}", { value0: url }));
      }
      budget.addChunk(url, chunk.value.byteLength);
      parts.push(decoder.decode(chunk.value, { stream: true }));
    }
    if (bytes === 0) budget.add(url, 0);
    parts.push(decoder.decode());
    return { contents: parts.join(""), bytes };
  } catch (error) {
    await reader.cancel(error).catch(() => undefined);
    throw error;
  }
}

