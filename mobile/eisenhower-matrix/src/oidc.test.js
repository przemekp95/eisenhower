import * as auth from 'expo-auth-session';
import * as store from 'expo-secure-store';
import { clearUserData, selectAccount } from './services/storage';
import { signIn, signOut, restoreSession, ensureAccessToken, getApiToken, clearTokens } from './authSession';

jest.mock('./services/storage', () => ({ clearUserData: jest.fn(), selectAccount: jest.fn() }));
jest.mock('expo-secure-store', () => ({
  getItemAsync: jest.fn(), setItemAsync: jest.fn(), deleteItemAsync: jest.fn(),
}));
jest.mock('expo-auth-session', () => ({
  AuthRequest: jest.fn(), exchangeCodeAsync: jest.fn(), refreshAsync: jest.fn(), revokeAsync: jest.fn(),
}));
const response = { accessToken: 'access', refreshToken: 'refresh', expiresIn: 300 };
const promptAsync = jest.fn();
beforeEach(() => {
  jest.resetAllMocks();
  let saved;
  store.setItemAsync.mockImplementation(async (_, value) => { saved = value; });
  store.deleteItemAsync.mockImplementation(async () => { saved = null; });
  store.getItemAsync.mockImplementation(async () => saved);
  auth.AuthRequest.mockImplementation(() => ({ promptAsync, codeVerifier: 'verifier' }));
  promptAsync.mockResolvedValue({ type: 'success', params: { code: 'code' } });
  auth.exchangeCodeAsync.mockResolvedValue(response);
  auth.refreshAsync.mockResolvedValue(response);
  auth.revokeAsync.mockResolvedValue(true);
});
afterEach(async () => { await signOut(); jest.useRealTimers(); });

it('exchanges the PKCE code, keeps access in memory and revokes refresh on logout', async () => {
  await signIn();
  expect(auth.AuthRequest).toHaveBeenCalledWith(expect.objectContaining({ usePKCE: true, scopes: ['openid'] }));
  expect(auth.exchangeCodeAsync).toHaveBeenCalledWith(expect.objectContaining({
    code: 'code', extraParams: { code_verifier: 'verifier' },
  }), expect.anything());
  expect(store.setItemAsync).toHaveBeenCalledWith(expect.any(String), 'refresh', expect.anything());
  expect(await ensureAccessToken()).toBe('access');
  await signOut();
  expect(auth.revokeAsync).toHaveBeenCalled();
  expect(store.deleteItemAsync).toHaveBeenCalled();
  expect(clearUserData).toHaveBeenCalledWith(true);
  expect(selectAccount).toHaveBeenCalledWith('access');
  expect(getApiToken()).toBeNull();
});
it('rotates on cold start and shares a single early refresh', async () => {
  jest.useFakeTimers();
  store.getItemAsync.mockResolvedValueOnce('old');
  await restoreSession();
  expect(clearUserData).not.toHaveBeenCalled();
  jest.setSystemTime(Date.now() + 285000);
  auth.refreshAsync.mockResolvedValue({ accessToken: 'next', expiresIn: 300 });
  expect(await Promise.all([ensureAccessToken(), ensureAccessToken()])).toEqual(['next', 'next']);
  expect(auth.refreshAsync).toHaveBeenCalledTimes(2);
  expect(auth.refreshAsync).toHaveBeenLastCalledWith(expect.objectContaining({ refreshToken: 'refresh' }), expect.anything());
  await clearTokens('access');
  expect(getApiToken()).toBe('next');
  await clearTokens('next');
  expect(getApiToken()).toBeNull();
});
it('does not resurrect a session after logout', async () => {
  let finish;
  store.getItemAsync.mockResolvedValueOnce('old');
  auth.refreshAsync.mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  const restoring = restoreSession();
  while (!finish) await Promise.resolve();
  await signOut();
  finish(response);
  await restoring.catch(() => {});
  expect(getApiToken()).toBeNull();
  expect(store.setItemAsync).not.toHaveBeenCalled();
});
it('retains offline credentials but removes rejected grants', async () => {
  store.getItemAsync.mockResolvedValueOnce('old');
  store.getItemAsync.mockResolvedValue('old');
  auth.refreshAsync.mockRejectedValueOnce(new Error('offline')).mockRejectedValueOnce({ code: 'invalid_grant' });
  await expect(restoreSession()).rejects.toThrow();
  expect(store.deleteItemAsync).not.toHaveBeenCalled();
  await restoreSession();
  expect(store.deleteItemAsync).toHaveBeenCalled();
});
it('handles cancellation and rejected callbacks without exchanging codes', async () => {
  promptAsync.mockResolvedValueOnce({ type: 'cancel' }).mockResolvedValueOnce({ type: 'error' });
  await signIn();
  await expect(signIn()).rejects.toThrow();
  expect(auth.exchangeCodeAsync).not.toHaveBeenCalled();
  await expect(ensureAccessToken()).rejects.toThrow();
});

it('finishes local logout when revocation is offline and blocks malformed grants', async () => {
  await signIn();
  auth.revokeAsync.mockRejectedValueOnce(new Error('offline'));
  await signOut();
  expect(getApiToken()).toBeNull();
  auth.exchangeCodeAsync.mockResolvedValueOnce({ accessToken: 'incomplete' });
  await expect(signIn()).rejects.toThrow('Invalid session');
  expect(await restoreSession()).toBeNull();
});

it('does not make the application available when secure storage fails', async () => {
  store.setItemAsync.mockRejectedValueOnce(new Error('keystore'));
  await expect(signIn()).rejects.toThrow('keystore');
  expect(getApiToken()).toBeNull();
});

it('attempts revocation even when the local deletion fails', async () => {
  await signIn();
  store.deleteItemAsync.mockRejectedValueOnce(new Error('locked'));
  await expect(signOut()).rejects.toThrow('locked');
  expect(auth.revokeAsync).toHaveBeenCalled();
  expect(getApiToken()).toBeNull();
});
