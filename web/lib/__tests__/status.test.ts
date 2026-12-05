import { describe, expect, it } from "vitest";
import { DEFAULT_FAILURE_MESSAGE, STATUS_LABEL, normalizeStatus, statusPollOutcome } from "@/lib/status";

describe("statusPollOutcome", () => {
  it("stops on failed and shows the worker's reason", () => {
    expect(statusPollOutcome({ status: "failed", failure_reason: "We could not process your DNA file." })).toEqual({
      kind: "failed",
      message: "We could not process your DNA file.",
    });
  });

  it("falls back to a generic message when a failure has no reason", () => {
    for (const failure_reason of [null, undefined, "", "   "]) {
      expect(statusPollOutcome({ status: "failed", failure_reason })).toEqual({ kind: "failed", message: DEFAULT_FAILURE_MESSAGE });
    }
  });

  it("finishes on complete", () => {
    expect(statusPollOutcome({ status: "complete" })).toEqual({ kind: "complete" });
  });

  it("keeps polling every in-flight and unrecognised state", () => {
    expect(statusPollOutcome({ status: "queued" })).toEqual({ kind: "pending", status: "queued" });
    expect(statusPollOutcome({ status: "awaiting_ai" })).toEqual({ kind: "pending", status: "analyzing" });
    expect(statusPollOutcome({ status: undefined })).toEqual({ kind: "pending", status: "unknown" });
  });

  it("ignores a stray reason on a submission that has not failed", () => {
    expect(statusPollOutcome({ status: "processing", failure_reason: "stale" })).toEqual({ kind: "pending", status: "analyzing" });
  });
});

describe("normalizeStatus", () => {
  it("collapses the backend's duplicate spellings", () => {
    expect(normalizeStatus("complete")).toBe("complete");
    expect(normalizeStatus("completed")).toBe("complete");
    expect(normalizeStatus("failed")).toBe("failed");
    expect(normalizeStatus("error")).toBe("failed");
  });

  it("maps every in-flight pipeline state to analyzing", () => {
    for (const raw of ["running", "processing", "awaiting_ai"]) {
      expect(normalizeStatus(raw)).toBe("analyzing");
    }
  });

  it("ignores case and surrounding whitespace", () => {
    expect(normalizeStatus("  Completed ")).toBe("complete");
  });

  it("returns unknown for empty or unrecognised values instead of guessing", () => {
    expect(normalizeStatus(null)).toBe("unknown");
    expect(normalizeStatus(undefined)).toBe("unknown");
    expect(normalizeStatus("")).toBe("unknown");
    expect(normalizeStatus("accepted")).toBe("unknown");
  });

  it("has a label for every status", () => {
    expect(STATUS_LABEL[normalizeStatus("queued")]).toBe("Queued");
    expect(STATUS_LABEL.unknown).toBe("Unknown");
  });
});
