import { Page } from '@playwright/test';

import { expect } from './fixtures';

// The Nectar theme's 403 page (theme/templates/403.html).  Django's
// PermissionDenied and Horizon's NotAuthorized (via not_authorized.html)
// both render it, with HTTP 403 and no redirect.
export const FORBIDDEN_TITLE = '403 Forbidden | ARDC Nectar Research Cloud';
export const FORBIDDEN_HEADING = 'You don’t have access to this page';
export const FORBIDDEN_TEXT =
  'Your account doesn’t have permission to view this content. Check that ' +
  'you’re working in the right project, or ask your project lead to grant ' +
  'you access. If you think you should have access, log out and log in ' +
  'again.';

/**
 * Open url and assert it answers with the 403 page, keeping the URL.
 * Opened directly there is no referrer, so the first button stays "Go home"
 * and the page's script never turns it into "Go back".
 */
export async function expect403Page(page: Page, url: string) {
  const response = await page.goto(url);
  expect(response, `no response for ${url}`).not.toBeNull();
  expect(response!.status(), url).toBe(403);
  await expect(page).toHaveURL(url);
  await expect(page).toHaveTitle(FORBIDDEN_TITLE);
  await expect(
    page.getByRole('heading', { level: 1, name: FORBIDDEN_HEADING }),
  ).toBeVisible();
  await expect(page.getByText(FORBIDDEN_TEXT)).toBeVisible();
  const goHome = page.getByRole('link', { name: 'Go home', exact: true });
  await expect(goHome).toBeVisible();
  await expect(goHome).toHaveAttribute('href', '/');
  await expect(
    page.getByRole('link', { name: 'Go back', includeHidden: true }),
  ).toHaveCount(0);
}
