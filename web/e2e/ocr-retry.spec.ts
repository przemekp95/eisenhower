import { test, expect } from '@playwright/test';

test('retry after a lost OCR write response preserves exactly two tasks', async ({
  page,
  request,
}, testInfo) => {
  const names = ['Plan', 'Meeting'].map(
    (name) => name + ' ' + testInfo.project.name + ' ' + testInfo.retry
  );
  const calls: string[] = [];
  await page.route('**/extract-tasks-from-image', (route) =>
    route.fulfill({
      json: {
        filename: 'sample.png',
        image_info: { size_bytes: 10, shape: 'unknown' },
        ocr: { extracted_text: names.join(' '), raw_tasks_detected: 2, method: 'fake' },
        classified_tasks: names.map((text) => ({
          text,
          quadrant: 0,
          quadrant_name: 'Do Now',
          confidence: 0.9,
        })),
        summary: {
          total_tasks: 2,
          quadrant_distribution: {
            counts: { 0: 2 },
            percentages: { 0: 100 },
            quadrant_names: { 0: 'Do Now' },
          },
        },
      },
    })
  );
  await page.route('**/tasks', async (route) => {
    if (route.request().method() !== 'POST') return route.continue();
    calls.push(route.request().headers()['idempotency-key']);
    const reply = await route.fetch();
    expect(reply.ok()).toBeTruthy();
    // Simulate a lost response only after the actual backend has committed.
    if (calls.length === 1) return route.abort('failed');
    return route.fulfill({ response: reply });
  });
  await page.addInitScript(() => localStorage.setItem('eisenhower-language', 'en'));
  await page.goto('/');
  await page.getByLabel('Access code').fill('test-api-token');
  await page.getByRole('button', { name: 'Enter the system' }).click();
  await page.getByRole('button', { name: 'Scan photo' }).click();
  await page
    .getByTestId('image-upload-input')
    .setInputFiles({
      name: 'sample.png',
      mimeType: 'image/png',
      buffer: Buffer.from(
        'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=',
        'base64'
      ),
    });
  const submit = page.getByRole('button', { name: 'Import selected' });
  await submit.click();
  await expect(page.getByText('Added: 1. Not added: 1.')).toBeVisible();
  await submit.click();
  await expect(page.getByText('Added: 1. Not added: 0.')).toBeVisible();
  expect(calls).toHaveLength(3);
  expect(calls[0]).toBeTruthy();
  expect(calls[0]).toEqual(calls[2]);
  expect(calls[1]).not.toEqual(calls[0]);
  const rows = await (
    await request.get((process.env.PLAYWRIGHT_API_URL ?? 'http://127.0.0.1:3101') + '/tasks', {
      headers: { authorization: 'Bearer test-api-token' },
    })
  ).json();
  for (const title of names)
    expect(rows.filter((x: { title: string }) => x.title === title)).toHaveLength(1);
});
