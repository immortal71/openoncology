import { expect, test, type Page } from "@playwright/test";

async function loadCase(page: Page, id: string, verdict: string | null, withheld = false) {
  const candidate = { drug_name: "Candidate A", rank_score: 0.81, matched_terms: ["BRAF V600E"] };
  await page.route("**/api/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/results/" + id) {
      await route.fulfill({ json: {
        submission_id: id, status: "complete", cancer_type: "Melanoma",
        mutations: [{ gene: "BRAF", hgvs: "p.Val600Glu", is_targetable: true }],
        sample_qc: verdict ? { qc_verdict: verdict, assessed: true } : null,
        evidence_provenance: { path: "stale_cache", is_current: false },
        algorithm_version: { version: "test-v1" },
      } });
    } else if (path === "/api/repurposing/" + id) {
      await route.fulfill({ json: {
        candidates: [candidate], evidence_provenance: { recommendations_withheld: withheld, withheld_reason: "Evidence review required" },
      } });
    } else {
      await route.fulfill({ json: {} });
    }
  });
  await page.goto("/results/" + id);
}

for (const [id, verdict, label] of [
  ["case-a", "FAIL", "Sample QC failed"],
  ["case-b", "WARN", "Sample QC warning"],
  ["case-c", null, "Sample QC not assessed"],
] as const) {
  test(`the handoff identifies ${id} for the same variant and candidate`, async ({ page }, testInfo) => {
    await loadCase(page, id, verdict);
    const header = page.locator("header");
    await expect(header.getByText(id, { exact: true })).toBeVisible();
    await expect(header.getByRole("link", { name: label })).toBeVisible();
    await expect(header.getByText(/Not established as current/)).toBeVisible();
    const ready = page.waitForEvent("download");
    await header.getByRole("button", { name: "Export Candidate A PDF" }).click();
    const download = await ready;
    expect(download.suggestedFilename()).toBe(id + "-braf-v600e-candidate-a-evidence-review.pdf");
    await download.saveAs(testInfo.outputPath(id + ".pdf"));
  });
}

test("withholding on the ranking endpoint suppresses candidate actions and ancillary recommendations", async ({ page }) => {
  await loadCase(page, "case-withheld", "WARN", true);
  await expect(page.getByRole("heading", { name: "Recommendations withheld" })).toBeVisible();
  await expect(page.getByRole("button", { name: /Export .* PDF/ })).toHaveCount(0);
  await expect(page.getByText("Additional reports and analyses")).toHaveCount(0);
});
