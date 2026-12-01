import { test, expect } from "@playwright/test";

const DEMO_ID = "demo-nsclc-kras-g12c";

/**
 * Home -> demo case, driven entirely through demo mode so it needs no backend.
 * The submit form POSTs to the API, so only its rendering is checked here.
 */
test.describe("home -> demo case journey (demo mode)", () => {
  test("submit page loads", async ({ page }) => {
    await page.goto("/submit");
    await expect(page.getByRole("heading", { name: /Submit case files/i })).toBeVisible();
    await expect(page.getByRole("button", { name: /Submit sample/i })).toBeVisible();
  });

  test("the home page opens the KRAS G12C demo case", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("link", { name: /View the demo case/i }).first().click();

    await expect(page).toHaveURL(new RegExp(`/results/${DEMO_ID}`));
    await expect(page.getByText("Non-Small Cell Lung Cancer").first()).toBeVisible();
    await expect(page.getByText("KRAS G12C").first()).toBeVisible();
    await expect(page.getByText(/Sotorasib/i).first()).toBeVisible();
  });

  test("the demo case shows its variants without calling a backend", async ({ page }) => {
    const apiCalls: string[] = [];
    page.on("request", (r) => {
      if (r.url().includes(":8000")) apiCalls.push(r.url());
    });
    await page.goto(`/results/${DEMO_ID}?view=variants`);
    await expect(page.getByText(/Gly12Cys/).first()).toBeVisible();
    await page.waitForLoadState("networkidle");
    expect(apiCalls).toEqual([]);
  });
});
