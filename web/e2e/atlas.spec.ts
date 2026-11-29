import { expect, test } from "@playwright/test";

for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
  test(`Atlas serves styled navigation and opens the example at ${viewport.width}px`, async ({ page }) => {
    await page.setViewportSize(viewport);
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto("/");
    await page.getByRole("link", { name: "Explore Evidence Atlas" }).click();
    await expect(page).toHaveURL(/\/atlas$/);
    await page.reload();
    const nav = page.getByRole("navigation", { name: "Primary" });
    await expect(nav).toHaveCSS("position", "sticky");
    await expect(page.locator("h1")).toBeVisible();
    await nav.getByRole("link", { name: /demo/i }).click();
    await expect(page.getByRole("heading", { name: "Sotorasib", exact: true })).toBeVisible();
    await page.getByRole("option", { name: /Adagrasib/i }).click();
    await expect(page.getByRole("button", { name: "Export Adagrasib PDF" })).toBeVisible();
  });
}

test("the bookmarked Atlas walkthrough opens in the production build", async ({ page }) => {
  const response = await page.goto("/lab/atlas#workspace");
  expect(response?.status()).toBe(200);
  await expect(page.locator("#workspace").getByRole("link", { name: "Open the full case" })).toBeVisible();
});
