import crypto from 'node:crypto';
import { test, expect } from '@playwright/test';

test.beforeEach(async ({ page, context }) => {
  // Build a valid signed session cookie (HMAC over "user_id|exp") using the
  // same secret the server was started with (webServer.env → SIGNING_SECRET).
  const exp = Math.floor(Date.now() / 1000) + 24 * 3600;
  const body = `testuser@example.com|${exp}`;
  const mac = crypto.createHmac('sha256', 'test-signing-secret')
    .update(body)
    .digest('hex')
    .slice(0, 32);
  await context.addCookies([
    {
      name: 'gleaner_session',
      value: `${body}|${mac}`,
      domain: 'localhost',
      path: '/',
    },
  ]);
});

test('dashboard loads with sync button', async ({ page }) => {
  await page.goto('/');

  // The sync button should be visible
  const syncBtn = page.locator('#syncBtn');
  await expect(syncBtn).toBeVisible({ timeout: 10000 });
  await expect(syncBtn).toContainText('synchroniseren');
});

test('sync shows result when backend returns valid JSON', async ({ page }) => {
  // Mock both endpoints the dashboard calls: settings save first, then sync.
  await page.route('**/api/settings', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: '{}' }));
  await page.route('**/api/gmail/sync', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        processed: 2,
        skipped: 1,
        errors: [],
        query: 'has:attachment newer_than:7d',
      }),
    });
  });

  await page.goto('/');

  // Wait for dashboard to load and sync button to be ready
  const syncBtn = page.locator('#syncBtn');
  await expect(syncBtn).toBeVisible({ timeout: 10000 });

  // Click the sync button
  await syncBtn.click();

  // Wait for the sync result banner to appear
  const syncResult = page.locator('#syncResult');
  await expect(syncResult).toBeVisible({ timeout: 10000 });

  // Verify the result is displayed correctly
  const resultText = await syncResult.textContent();
  expect(resultText).toContain('2 mail(s) verwerkt');
  expect(resultText).toContain('1 overgeslagen');
});

test('sync shows error message instead of crashing on non-JSON 500', async ({ page }) => {
  // Mock both endpoints the dashboard calls: settings save first, then sync.
  await page.route('**/api/settings', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: '{}' }));
  // Mock the sync endpoint to return a non-JSON 500 (plain text HTML page)
  // This reproduces the reported bug: "Unexpected token 'I', 'Internal S'... is not valid JSON"
  await page.route('**/api/gmail/sync', async (route) => {
    await route.fulfill({
      status: 500,
      contentType: 'text/html',
      body: '<html><body>Internal Server Error</body></html>',
    });
  });

  await page.goto('/');

  // Wait for dashboard to load and sync button to be ready
  const syncBtn = page.locator('#syncBtn');
  await expect(syncBtn).toBeVisible({ timeout: 10000 });

  // Click the sync button
  await syncBtn.click();

  // After the fix: an error banner should appear instead of an uncaught JS crash
  const syncResult = page.locator('#syncResult');
  await expect(syncResult).toBeVisible({ timeout: 10000 });

  const errorText = await syncResult.textContent();
  // Should show a friendly error, not an uncaught "Unexpected token" JS exception
  expect(errorText).toContain('Fout');
});