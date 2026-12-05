import { expect, test, type Page } from "@playwright/test";
import { readFile } from "node:fs/promises";

async function mockCase(page: Page, id: string, verdict: string | null, withheld = false) {
  const candidate = { drug_name: "Candidate A", rank_score: 0.81, matched_terms: ["BRAF V600E"] };
  await page.route("**/api/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/results/" + id) {
      await route.fulfill({ json: {
        submission_id: id, status: "complete", cancer_type: "Melanoma",
        mutations: [
          { gene: "BRAF", hgvs: "p.Val600Glu", is_targetable: true, vaf: 0, depth: 94, cosmic_id: "COSM476" },
          { gene: "TP53", hgvs: "p.Arg175His", is_targetable: false },
        ],
        sample_qc: verdict ? { qc_verdict: verdict, assessed: true } : null,
        evidence_provenance: { path: "stale_cache", is_current: false },
        algorithm_version: { version: "test-v1" },
      } });
    } else if (path === "/api/submit/" + id + "/status") {
      await route.fulfill({ json: { submission_id: id, status: "complete", cancer_type: "Melanoma" } });
    } else if (path === "/api/repurposing/" + id) {
      await route.fulfill({ json: {
        candidates: [candidate], evidence_provenance: { recommendations_withheld: withheld, withheld_reason: "Evidence review required" },
      } });
    } else {
      await route.fulfill({ json: {} });
    }
  });
}

for (const [id, verdict, label] of [
  ["case-a", "PASS", "Sample QC passed"],
  ["case-b", "PASS", "Sample QC passed"],
  ["case-c", "PASS", "Sample QC passed"],
] as const) {
  test(`the handoff identifies ${id} for the same variant and candidate`, async ({ page }, testInfo) => {
    await mockCase(page, id, verdict);
    await page.goto("/results/" + id);
    const header = page.locator("header");
    await page.getByText("Sequencing details for BRAF V600E", { exact: true }).click();
    await expect(page.getByText("0%", { exact: true })).toBeVisible();
    await expect(page.getByRole("link", { name: "COSM476" })).toBeVisible();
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

for (const [id, verdict] of [
  ["qc-failed", "FAIL"],
  ["qc-warning", "WARN"],
  ["qc-missing", null],
] as const) {
  test(`${id} withholds the candidate handoff`, async ({ page }) => {
    await mockCase(page, id, verdict);
    await page.goto("/results/" + id);
    await expect(page.getByRole("heading", { name: "Ranking withheld after quality check" })).toBeVisible();
    await expect(page.getByRole("button", { name: /Export .* PDF/ })).toHaveCount(0);
  });
}

test("withholding on the ranking endpoint suppresses candidate actions and ancillary recommendations", async ({ page }) => {
  await mockCase(page, "case-withheld", "PASS", true);
  await page.goto("/results/case-withheld");
  await expect(page.getByRole("heading", { name: "Recommendations withheld" })).toBeVisible();
  await expect(page.getByRole("button", { name: /Export .* PDF/ })).toHaveCount(0);
  await expect(page.getByText("Additional reports and analyses")).toHaveCount(0);
});

test("submission form posts both files, polls and hands off the completed case", async ({ page }) => {
  const id = "upload-fixture";
  await mockCase(page, id, "PASS");
  await page.route("**/api/submit/", async route => {
    const request = route.request();
    expect(request.method()).toBe("POST");
    expect(request.headers()["content-type"]).toContain("multipart/form-data");
    const body = request.postDataBuffer()?.toString();
    for (const part of ['name="biopsy_file"', 'name="dna_file"', 'name="cancer_type"', "Melanoma", "##fileformat=VCF"]) {
      expect(body).toContain(part);
    }
    await route.fulfill({ json: { submission_id: id, status: "queued", job_id: "fixture-job" } });
  });
  await page.route("**/api/submit/" + id + "/status", route => route.fulfill({ json: { submission_id: id, status: "processing" } }), { times: 1 });
  await page.goto("/submit");
  await page.getByLabel("Cancer type").fill("Melanoma");
  await page.getByLabel("Biopsy report file").setInputFiles({ name: "synthetic.txt", mimeType: "text/plain", buffer: Buffer.from("Synthetic browser test") });
  await page.getByLabel("DNA or genomic file").setInputFiles({
    name: "sample_dna.vcf", mimeType: "text/plain", buffer: await readFile("../samples/sample_dna.vcf"),
  });
  await page.getByRole("button", { name: "Submit sample" }).click();
  await page.getByRole("link", { name: "Track status" }).click();
  await expect(page).toHaveURL(/\/results\/upload-fixture/, { timeout: 15000 });
  const ready = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export Candidate A PDF" }).click();
  expect((await ready).suggestedFilename()).toContain(id);
});

test("a denied Results request exposes no case or export", async ({ page }) => {
  await page.route("**/api/results/denied-case", route => route.fulfill({ status: 403, json: { detail: "Access denied" } }));
  await page.goto("/results/denied-case");
  await expect(page.getByText("Unable to load result")).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole("button", { name: /Export .* PDF/ })).toHaveCount(0);
});

test("the off-indication candidate retains its qualifier without a KRAS trial", async ({ page }) => {
  await page.goto("/results/demo-nsclc-kras-g12c?candidate=CHEMBL3353410");
  await expect(page.getByRole("heading", { name: "Osimertinib", exact: true })).toBeVisible();
  await expect(page.getByText(/different indication \(EGFR\)/).first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "Clinical literature" })).toHaveCount(0);
});
