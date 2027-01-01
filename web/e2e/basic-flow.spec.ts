import AxeBuilder from '@axe-core/playwright';
import { expect, type Locator, type Page, test } from '@playwright/test';

function quadrant(page: Page, name: string): Locator {
  return page.locator('section').filter({
    has: page.getByRole('heading', { name, exact: true }),
  });
}

function taskCard(scope: Locator | Page, title: string): Locator {
  return scope.locator('article').filter({ hasText: title });
}

async function enter(page: Page, code = 'test-api-token') {
  await page.getByLabel('Kod dostępu').fill(code);
  await page.getByRole('button', { name: 'Wejdź do systemu' }).click();
}

async function expectAccessible(page: Page) {
  const accessibility = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze();
  expect(accessibility.violations).toEqual([]);
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.clear();
    localStorage.setItem('eisenhower-language', 'pl');
  });
  await page.route('**/calendar/status', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ status: 'disconnected', canConnect: false, connection: null }),
    })
  );
  await page.goto('/');
});

test('explains access and rejects an incorrect code without losing focus', async ({ page }) => {
  await expect(page.getByText(/kod dostępu, który otrzymasz od administratora/i)).toBeVisible();
  await enter(page, 'wrong-code');

  const alert = page.getByRole('alert');
  await expect(alert).toContainText(/nieprawidłowy lub wygasł/i);
  await expect(page.getByLabel('Kod dostępu')).toBeFocused();
  await expect(page.getByText(/przechowywany tylko do zamknięcia tej karty/i)).toBeVisible();
});

test('shows a task-first, honest and accessible board at the current viewport', async ({
  page,
}) => {
  await enter(page);
  await expect(page.getByRole('heading', { level: 1, name: 'Eisenhower Matrix' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Dodaj zadanie' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Administracja' })).toHaveCount(0);
  await expect(page.getByText('Dane są aktualne', { exact: false })).toBeVisible();
  await expect(quadrant(page, 'Zrób teraz')).toBeVisible();
  await expect(quadrant(page, 'Zaplanuj')).toBeVisible();
  await expect(quadrant(page, 'Deleguj')).toBeVisible();
  await expect(quadrant(page, 'Usuń')).toBeVisible();

  const formBox = await page.getByRole('button', { name: 'Dodaj zadanie' }).boundingBox();
  const viewport = page.viewportSize();
  expect(formBox).not.toBeNull();
  expect(viewport).not.toBeNull();
  expect(formBox!.y).toBeLessThan(viewport!.height);
  await expect(page.getByText(/CRUD|backend|Pixi|GSAP|Lenis|runtime|provider/i)).toHaveCount(0);
  await expectAccessible(page);
});

test('shows offline state, never claims current data, and recovers locally', async ({ page }) => {
  await enter(page);
  await expect(page.getByText('Dane są aktualne', { exact: false })).toBeVisible();

  let failTaskLoad = true;
  await page.route(
    (url) => url.pathname.endsWith('/tasks'),
    async (route) => {
      if (failTaskLoad && route.request().method() === 'GET') {
        await route.abort('internetdisconnected');
        return;
      }
      await route.continue();
    }
  );
  await page.getByRole('button', { name: 'Odśwież tablicę' }).click();
  await expect(page.getByRole('alert')).toContainText('Brak połączenia');
  await expect(page.getByText('Dane są aktualne')).toHaveCount(0);

  failTaskLoad = false;
  await page.getByRole('button', { name: 'Spróbuj ponownie' }).click();
  await expect(page.getByText('Dane są aktualne', { exact: false })).toBeVisible();
});

test('keeps technical administration out and starts the business calendar connection', async ({
  page,
}) => {
  let returnPath = '';
  await page.route('**/calendar/status', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ status: 'disconnected', canConnect: true, connection: null }),
    });
  });
  const authorizationUrl = 'https://accounts.google.com/o/oauth2/auth?state=e2e-safe';
  await page.route('https://accounts.google.com/**', (route) =>
    route.fulfill({ contentType: 'text/html', body: '<title>Authorization</title>' })
  );
  await page.route('**/calendar/oauth/start', async (route) => {
    returnPath = (route.request().postDataJSON() as { returnPath: string }).returnPath;
    await route.fulfill({
      status: 201,
      contentType: 'application/json',
      body: JSON.stringify({ authorizationUrl }),
    });
  });
  await enter(page);
  await expect(page.getByLabel('Tytuł zadania')).toHaveValue('');
  await expect(page.getByRole('button', { name: 'Administracja' })).toHaveCount(0);
  await expect(page.getByText(/provider|model|retrain|training data|n8n|outbox/i)).toHaveCount(0);
  await page.getByRole('button', { name: 'Integracje' }).click();
  await expect(page.getByRole('heading', { name: 'Synchronizacja kalendarza' })).toBeVisible();
  await page.getByRole('button', { name: 'Połącz Google Calendar' }).click();
  await expect(page).toHaveURL(authorizationUrl);
  expect(returnPath).toBe('/');
});

test('creates, edits, classifies and permanently deletes a task with keyboard controls', async ({
  page,
}) => {
  // The flow includes a complete WCAG scan after six persisted mutations.
  // Narrow mobile CI runners need enough time for Axe without skipping checks.
  test.setTimeout(75_000);
  await enter(page);
  await expect(page.getByText('Dane są aktualne', { exact: false })).toBeVisible();

  const title = `E2E smoke ${Date.now()}`;
  const editedTitle = `${title} edited`;
  const description = 'flow through decisions';

  await page.getByLabel('Tytuł zadania').fill(title);
  await page.getByLabel('Opis').fill(description);
  await page.getByRole('checkbox', { name: 'Pilne', exact: true }).focus();
  await page.keyboard.press('Space');
  await page.getByRole('checkbox', { name: 'Ważne', exact: true }).focus();
  await page.keyboard.press('Space');
  await page.getByRole('button', { name: 'Dodaj zadanie' }).focus();
  await page.keyboard.press('Enter');

  const createdCard = taskCard(quadrant(page, 'Zrób teraz'), title);
  await expect(createdCard).toBeVisible();
  await expect(createdCard.getByText(description)).toBeVisible();

  await createdCard.getByRole('button', { name: `Edytuj ${title}` }).focus();
  await page.keyboard.press('Enter');
  await page.getByLabel('Tytuł edytowanego zadania').fill(editedTitle);
  await page.getByLabel('Opis edytowanego zadania').fill('opis po edycji');
  await page.getByRole('button', { name: 'Zapisz zmiany' }).focus();
  await page.keyboard.press('Enter');
  const editedCard = taskCard(quadrant(page, 'Zrób teraz'), editedTitle);
  await expect(editedCard).toBeVisible();
  await expect(editedCard.getByText('opis po edycji')).toBeVisible();

  await editedCard.getByLabel(`Przełącz ważność zadania ${editedTitle}`).focus();
  await page.keyboard.press('Enter');
  const delegatedCard = taskCard(quadrant(page, 'Deleguj'), editedTitle);
  await expect(delegatedCard).toBeVisible();
  await delegatedCard.getByLabel(`Przełącz pilność zadania ${editedTitle}`).focus();
  await page.keyboard.press('Enter');

  const removableCard = taskCard(quadrant(page, 'Usuń'), editedTitle);
  await expect(removableCard).toBeVisible();
  await removableCard
    .getByRole('button', { name: `Przenieś do kosza ${editedTitle}`, exact: true })
    .press('Enter');
  await expect(page.getByRole('heading', { name: editedTitle, exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: 'Kosz', exact: true }).click();
  const trashedCard = taskCard(page, editedTitle);
  await trashedCard
    .getByRole('button', { name: `Usuń trwale ${editedTitle}`, exact: true })
    .press('Enter');
  await trashedCard.getByRole('button', { name: 'Potwierdź trwałe usunięcie' }).press('Enter');
  await expect(page.getByRole('heading', { name: editedTitle, exact: true })).toHaveCount(0);
  await expectAccessible(page);
});
