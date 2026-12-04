import { test, expect } from "@playwright/test";

const DEMO_ID = "demo-nsclc-kras-g12c";

/**
 * Check that the upload form loads and that the Atlas demo case renders
 * without a backend.
 */
test.describe("submit form and demo results", () => {
  test("submit page loads the upload form", async ({ page }) => {
    await page.goto("/submit");
    await expect(page.getByRole("heading", { name: "Submit case files" })).toBeVisible();
    await expect(page.getByRole("textbox", { name: "Cancer type" })).toBeVisible();
  });

  test("Atlas links to the rendered KRAS G12C case", async ({ page }) => {
    await page.goto("/atlas");
    await page.getByRole("link", { name: /Explore the demo case/i }).click();

    await expect(page).toHaveURL(new RegExp(`/results/${DEMO_ID}`));

    // Core evidence surfaced by the demo results page.
    await expect(page.getByText("Non-Small Cell Lung Cancer").first()).toBeVisible();
    await expect(page.getByRole("heading", { name: "KRAS G12C", exact: true })).toBeVisible();
    // Top-ranked drug candidate from DEMO_REPURPOSING.
    await expect(page.getByText(/Sotorasib/i).first()).toBeVisible();
  });

  test("direct navigation to the demo results id renders the mutation table", async ({ page }) => {
    await page.goto(`/results/${DEMO_ID}`);
    // The KRAS G12C variant (p.Gly12Cys) appears in the mutation table.
    await expect(page.getByText(/p\.Gly12Cys/).first()).toBeVisible();
    await expect(page.getByText(/Sotorasib/i).first()).toBeVisible();
  });
});
