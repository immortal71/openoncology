import { describe, it, expect, afterEach, vi } from "vitest";
import { NextRequest } from "next/server";
import { middleware } from "../../middleware";

function visit(path: string) {
  return middleware(new NextRequest(`https://www.oncopurpose.com${path}`));
}

describe("route protection", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("sends an unauthenticated submit visit to login by default", () => {
    const res = visit("/submit");
    expect(res.status).toBe(307);
    expect(res.headers.get("location")).toContain("/login");
  });

  it("lets invite-only deployments reach the submit page and its status page", () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_MODE", "invite");
    expect(visit("/submit").headers.get("location")).toBeNull();
    expect(visit("/submit/analysis").headers.get("location")).toBeNull();
  });

  it("keeps every other protected route protected in invite mode", () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_MODE", "invite");
    expect(visit("/dashboard").headers.get("location")).toContain("/login");
    expect(visit("/oncologist").headers.get("location")).toContain("/login");
  });
});
