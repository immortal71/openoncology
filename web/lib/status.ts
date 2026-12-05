export type SubmissionStatus = "queued" | "analyzing" | "complete" | "failed" | "unknown";

const ALIASES: Record<string, SubmissionStatus> = {
  queued: "queued",
  pending: "queued",
  running: "analyzing",
  processing: "analyzing",
  awaiting_ai: "analyzing",
  analyzing: "analyzing",
  complete: "complete",
  completed: "complete",
  failed: "failed",
  error: "failed",
};

export const STATUS_LABEL: Record<SubmissionStatus, string> = {
  queued: "Queued",
  analyzing: "Analyzing",
  complete: "Complete",
  failed: "Failed",
  unknown: "Unknown",
};

export function normalizeStatus(raw: string | null | undefined): SubmissionStatus {
  if (!raw) return "unknown";
  return ALIASES[raw.trim().toLowerCase()] ?? "unknown";
}

export const DEFAULT_FAILURE_MESSAGE =
  "The analysis stopped before it finished. Check the file formats and submit the sample again.";

export type StatusPollOutcome =
  | { kind: "complete" }
  | { kind: "failed"; message: string }
  | { kind: "pending"; status: SubmissionStatus };

/**
 * What the progress page does with one status response. A failed submission is
 * terminal: polling stops and the worker's reason is shown, or a generic one
 * when the submission failed before reasons were recorded.
 */
export function statusPollOutcome(res: { status?: string | null; failure_reason?: string | null }): StatusPollOutcome {
  const status = normalizeStatus(res.status);
  if (status === "complete") return { kind: "complete" };
  if (status === "failed") {
    const reason = res.failure_reason?.trim();
    return { kind: "failed", message: reason || DEFAULT_FAILURE_MESSAGE };
  }
  return { kind: "pending", status };
}
