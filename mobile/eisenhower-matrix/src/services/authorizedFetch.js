import { clearTokens, ensureAccessToken } from '../authSession';
import { captureUserScope } from './userScope';

export async function authorizedFetch(url, init = {}, primary = true) {
  const isCurrent = captureUserScope();
  const token = await ensureAccessToken();
  if (!isCurrent()) throw new Error('Session changed');
  const headers = { ...init.headers, Authorization: `Bearer ${token}` };
  const response = await globalThis.fetch(url, { ...init, headers });
  if (!isCurrent()) throw new Error('Session changed');
  if (primary && response.status === 401) await clearTokens(token);
  return response;
}

// The AI service has its own verifier. Only the task API can invalidate the app session.
export function authorizedAiFetch(url, init) {
  return authorizedFetch(url, init, false);
}
