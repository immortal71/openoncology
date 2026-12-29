import { expect, test } from "@playwright/test";

for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
  test(`Atlas reviewer can trace the near-tie and export the selected drug at ${viewport.width}px`, async ({ page }, testInfo) => {
    await page.setViewportSize(viewport);
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto("/");
    await expect(page).toHaveURL(/\/atlas$/);
    await page.reload();
    const nav = page.getByRole("navigation", { name: "Primary" });
    await expect(nav).toHaveCSS("position", "sticky");
    await expect(page.locator("h1")).toBeVisible();
    const ribbon = page.locator('section[aria-labelledby="hero-title"] canvas:visible');
    await expect.poll(() => ribbon.evaluate(element => {
      const canvas = element as HTMLCanvasElement;
      const context = canvas.getContext("2d");
      if (!context || !canvas.width || !canvas.height) return false;
      const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
      return pixels.some((value, i) => i % 4 === 3 && value > 10);
    }), { message: "The visible evidence ribbon has painted pixels" }).toBe(true);
    await nav.getByRole("link", { name: /^(View the case|Case)$/ }).click();
    await expect(page.getByRole("heading", { name: "KRAS G12C", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Sotorasib", exact: true })).toBeVisible();
    await expect(page.getByText(/They are not response probabilities/)).toBeVisible();
    await page.getByRole("button", { name: "Compare with Adagrasib" }).click();
    await expect(page.getByText(/Why the 0\.01 score gap exists: Not recorded/)).toBeVisible();
    await expect(page.getByRole("row", { name: /Case score 0\.98 0\.97/ })).toBeVisible();
    await page.getByRole("option", { name: /Adagrasib/i }).click();
    await page.getByRole("button", { name: /Inspect sources for Adagrasib/ }).click();
    await expect(page.getByRole("heading", { name: "Sources for Adagrasib" })).toBeVisible();
    await expect(page.getByRole("row", { name: /OpenTargets.*0\.88.*Not stored/ })).toBeVisible();
    await page.getByRole("button", { name: /Back to Adagrasib report/ }).click();
    const ready = page.waitForEvent("download");
    await page.getByRole("button", { name: "Export Adagrasib PDF" }).click();
    const report = await ready;
    expect(report.suggestedFilename()).toBe("demo-nsclc-kras-g12c-kras-g12c-adagrasib-evidence-review.pdf");
    await report.saveAs(testInfo.outputPath("selected-candidate.pdf"));
    await page.getByRole("link", { name: /OpenOncology home/ }).click();
    await expect(page).toHaveURL(/\/atlas$/);
  });
}

test("the bookmarked Atlas walkthrough opens in the production build", async ({ page }) => {
  const response = await page.goto("/lab/atlas#workspace");
  expect(response?.status()).toBe(200);
  await expect(page).toHaveURL(/\/atlas#workspace$/);
  await expect(page.locator("#workspace").getByRole("link", { name: "Open the full case" })).toBeVisible();
});

test("old Results links keep the selected candidate", async ({ page }) => {
  await page.goto("/lab/ws-a?scenario=initial&candidate=CHEMBL4594350");
  await expect(page).toHaveURL(/\/results\/demo-nsclc-kras-g12c\?/);
  await expect(page.getByRole("heading", { name: "Adagrasib", exact: true })).toBeVisible();
});
