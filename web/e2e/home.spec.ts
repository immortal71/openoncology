import { test, expect } from "@playwright/test";

test.describe("home page", () => {
  test("renders the landing page with the product title", async ({ page }) => {
    await page.goto("/");
    await expect(page).toHaveTitle(/OpenOncology/);
    await expect(page).toHaveURL(/\/atlas$/);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Tumor mutations, matched to cancer drug evidence.");
  });

  test("does not surface a Next.js error overlay on load", async ({ page }) => {
    await page.goto("/");
    await expect(page.locator("text=Application error")).toHaveCount(0);
    await expect(page.locator("text=Unhandled Runtime Error")).toHaveCount(0);
  });
});
