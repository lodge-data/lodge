import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import type { FilePromotionResult } from "./filePromotion";

interface PromotionJob {
  id: string;
  status: string;
  error_message: string | null;
  /** Fixable cause of a failed job, e.g. `ai_not_configured`. */
  error_code?: string | null;
  result_details: {
    phase_label?: string;
    completed_chunks?: number;
    total_chunks?: number;
    promotion_result?: FilePromotionResult;
  } | null;
}

export function useFilePromotionJob(
  projectId: string,
  fileId: string,
  trackDocument: boolean,
) {
  const [job, setJob] = useState<PromotionJob | null>(null);
  const [result, setResult] = useState<FilePromotionResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [revision, setRevision] = useState(0);
  const refresh = useCallback(() => setRevision((value) => value + 1), []);

  useEffect(() => {
    if (!trackDocument) {
      queueMicrotask(() => setLoading(false));
      return;
    }
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      try {
        const jobs = await apiFetch<PromotionJob[]>(
          `/jobs?project_id=${projectId}&source_file_id=${fileId}&limit=1`,
          { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        const latest = jobs[0] ?? null;
        setJob(latest);
        setResult(latest?.result_details?.promotion_result ?? null);
        setError(null);
        setLoading(false);
        if (latest && ["pending", "running"].includes(latest.status)) {
          timer = setTimeout(() => void poll(), 1500);
        }
      } catch (cause) {
        if (controller.signal.aborted) return;
        setError(
          cause instanceof Error
            ? cause.message
            : "Could not check document processing",
        );
        setLoading(false);
      }
    };
    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [projectId, fileId, revision, trackDocument]);

  const submit = async () => {
    setSubmitting(true);
    setError(null);
    try {
      const created = await apiFetch<FilePromotionResult>(
        `/projects/${projectId}/files/${fileId}/promote?defer_processing=true`,
        { method: "POST" },
      );
      if (created.status === "pending" && created.job_id) {
        setJob({
          id: created.job_id,
          status: "pending",
          error_message: null,
          result_details: { phase_label: "Waiting to process document" },
        });
        refresh();
      } else setResult(created);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Conversion failed");
    } finally {
      setSubmitting(false);
    }
  };

  const cancel = async () => {
    if (!job) return;
    setSubmitting(true);
    try {
      await apiFetch(`/jobs/${job.id}/cancel`, { method: "POST" });
      refresh();
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : "Could not cancel document processing",
      );
    } finally {
      setSubmitting(false);
    }
  };

  return {
    job,
    result,
    error,
    loading,
    submitting,
    submit,
    cancel,
    refresh,
    processing: Boolean(job && ["pending", "running"].includes(job.status)),
  };
}
