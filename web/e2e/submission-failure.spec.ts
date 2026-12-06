import { expect, test } from "@playwright/test";

test("a failed submission shows its reason and stops polling", async ({ page }) => {
  const id = "failed-fixture";
  const reason = "We could not process your DNA file. Please check that it is a valid VCF, FASTQ or BAM file and submit it again.";
  let polls = 0;
  await page.route("**/api/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === `/api/submit/${id}/status`) {
      polls += 1;
      await route.fulfill({ json: { submission_id: id, status: "failed", failure_reason: reason } });
    } else {
      await route.fulfill({ json: {} });
    }
  });

  await page.goto(`/submit/analysis?id=${id}`);
  await expect(page.getByRole("heading", { name: "Analysis failed" })).toBeVisible({ timeout: 20000 });
  await expect(page.getByText(reason)).toBeVisible();
  await page.waitForTimeout(3000);
  expect(polls).toBe(1);
});
