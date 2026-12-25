import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch, ApiRequestError } from "@/api/client";
import { inferWithModelDeployment, type ModelInferenceResult } from "./api";
import { cancelInferenceRequest, inferenceStatusByKey, type ModelInferenceStatus } from "./inferenceRequests";

interface ActiveRequest { deploymentId: string; key: string; startedAt: number }

function savedRequest(storageKey: string): ActiveRequest | null {
  if (typeof sessionStorage === "undefined") return null;
  try {
    const value = JSON.parse(sessionStorage.getItem(storageKey) ?? "null");
    return value && typeof value.deploymentId === "string" && typeof value.key === "string" &&
      typeof value.startedAt === "number" ? value : null;
  } catch (error) {
    console.warn("Could not restore model inference progress", error);
    return null;
  }
}

function persistRequest(storageKey: string, request: ActiveRequest | null) {
  try {
    if (request) sessionStorage.setItem(storageKey, JSON.stringify(request));
    else sessionStorage.removeItem(storageKey);
  } catch (error) {
    console.warn("Could not save model inference progress for refresh", error);
  }
}

export function useModelInference(modelId: string) {
  const storageKey = `lodge-model-inference:${modelId}`;
  const [active, setActive] = useState<ActiveRequest | null>(() => savedRequest(storageKey));
  const [status, setStatus] = useState<ModelInferenceStatus | null>(null);
  const [result, setResult] = useState<ModelInferenceResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cancelPending, setCancelPending] = useState(false);
  const currentKey = useRef(active?.key);
  const post = useRef<AbortController | null>(null);

  useEffect(() => () => post.current?.abort(), []);

  const finish = useCallback((key: string) => {
    if (currentKey.current !== key) return;
    currentKey.current = undefined;
    post.current?.abort();
    post.current = null;
    persistRequest(storageKey, null);
    setActive(null);
    setCancelPending(false);
  }, [storageKey]);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        let next = await inferenceStatusByKey(active!.deploymentId, active!.key, controller.signal);
        if (controller.signal.aborted) return;
        if (next && cancelPending && !["succeeded", "failed", "cancelled"].includes(next.phase)) {
          next = await cancelInferenceRequest(next.request_id);
        }
        if (controller.signal.aborted) return;
        setStatus(next);
        if (next) setError(null);
        if (next?.phase === "succeeded") {
          const complete = await apiFetch<ModelInferenceResult>(`/model-inference-requests/${next.request_id}/result`, { signal: controller.signal });
          if (controller.signal.aborted) return;
          setResult(complete);
          setError(null);
          finish(active!.key);
          return;
        }
        if (next && ["failed", "cancelled"].includes(next.phase)) {
          setError(next.error_code === "inference_cancelled" ? null : next.error_message);
          finish(active!.key);
          return;
        }
      } catch (failure) {
        if (controller.signal.aborted) return;
        setError(failure instanceof Error ? failure.message : String(failure));
        if (failure instanceof ApiRequestError && failure.status >= 400 && failure.status < 500) {
          finish(active!.key);
          return;
        }
      }
      timer = setTimeout(poll, 2000);
    }
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [active, cancelPending, finish]);

  function run(deploymentId: string, rows: Array<Record<string, unknown>>) {
    const request = { deploymentId, key: crypto.randomUUID(), startedAt: Date.now() };
    currentKey.current = request.key;
    persistRequest(storageKey, request);
    setStatus(null);
    setResult(null);
    setError(null);
    setCancelPending(false);
    setActive(request);
    const controller = new AbortController();
    post.current = controller;
    void inferWithModelDeployment(deploymentId, rows, request.key, controller.signal).then(
      (complete) => {
        if (currentKey.current !== request.key) return;
        setResult(complete);
        setError(null);
        finish(request.key);
      },
      (failure: unknown) => {
        if (controller.signal.aborted || currentKey.current !== request.key) return;
        setError(failure instanceof Error ? failure.message : String(failure));
        // A disconnected client does not cancel an admitted server request.
        // Continue reading its durable outcome; never submit it a second time.
        if (failure instanceof ApiRequestError && failure.status >= 400 && failure.status < 500) {
          finish(request.key);
        }
      },
    );
  }

  return { active, status, result, error, cancelPending, run, cancel: () => setCancelPending(true) };
}
