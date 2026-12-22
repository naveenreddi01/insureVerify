import { expect, test } from "@playwright/test";

// Requires the backend running with seed data (see README).
test("dashboard shows KPIs and navigates to a claim", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
  await expect(page.getByText("Total claims")).toBeVisible();
  await page.getByRole("link", { name: "Claims" }).first().click();
  await expect(page.getByRole("heading", { name: "Claims" })).toBeVisible();
});

test("filter claims by category", async ({ page }) => {
  await page.goto("/claims");
  await page.getByLabel("Category").selectOption("vehicle");
  await expect(page).toHaveURL(/category=vehicle/);
  for (const cell of await page.locator("tbody tr td:nth-child(3)").allTextContents()) expect(cell).toContain("Vehicle");
});

test("analyst cannot record a decision", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Switch development user").selectOption("analyst@insureverify.dev");
  await page.goto("/claims?category=health");
  await page.locator("tbody tr").first().click();
  await page.getByRole("tab", { name: /Decision/ }).click();
  await expect(page.getByText(/can't decide this claim|locked/)).toBeVisible();
});
