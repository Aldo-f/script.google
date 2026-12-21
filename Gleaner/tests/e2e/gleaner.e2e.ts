import { test, expect } from '@playwright/test';

test('unauthenticated root redirects to login', async ({ page }) => {
  await page.goto('/');
  await expect(page).toHaveURL(new RegExp(`/login\\?next=${encodeURIComponent('/')}`));
});

test('login page renders google sign-in button', async ({ page }) => {
  await page.goto('/login');
  await expect(page.locator('.google-btn')).toBeVisible();
});

test('dashboard redirects unauthenticated user to login', async ({ page }) => {
  await page.goto('/dashboard/');
  await expect(page).toHaveURL(/\/login\?next=/);
});

test('logout clears session and redirects to login', async ({ page }) => {
  await page.goto('/logout');
  await expect(page).toHaveURL(/\/login$/);
});

test('api requires authentication (401 when unauthenticated)', async ({ request }) => {
  const res = await request.get('/api/downloads');
  expect(res.status()).toBe(401);
  expect(await res.json()).toMatchObject({ detail: 'missing bearer token' });
});
test('mobile login and privacy at 360px', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await page.goto('/login');
  await expect(page.locator('.google-btn')).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth);
  expect(overflow).toBeLessThanOrEqual(360);
  await page.goto('/privacy');
  await expect(page.getByText('Privacyverklaring Gleaner')).toBeVisible();
});
