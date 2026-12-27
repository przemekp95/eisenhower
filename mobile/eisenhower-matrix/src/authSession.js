let apiToken = null;
const listeners = new Set();

export function getApiToken() {
  return apiToken;
}

export const getAccessToken = getApiToken;

export function setApiToken(token) {
  apiToken = String(token || '').trim() || null;
  listeners.forEach((listener) => listener());
}

export const setAccessToken = setApiToken;

export function clearApiToken() {
  apiToken = null;
  listeners.forEach((listener) => listener());
}


export function subscribeToApiToken(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

// The system browser owns the Keycloak cookies. Only the refresh credential
// survives process death, protected by Android Keystore / iOS Keychain.
const clientId = 'eisenhower-mobile';
const redirectUri = 'eisenhowermatrix://oauth/callback';
const protocol = (require('./config').mobileConfig.appOrigin || new URL(require('./config').mobileConfig.apiUrl).origin) + '/identity/realms/eisenhower/protocol/openid-connect';
const endpoints = {
  authorizationEndpoint: protocol + '/auth',
  tokenEndpoint: protocol + '/token',
  revocationEndpoint: protocol + '/revoke',
};
const key = 'eisenhower.keycloak.refresh.v1';
let expiresAt = 0;
let epoch = 0;
let refreshing;
let storage = Promise.resolve();

function serialize(operation) {
  const result = storage.then(operation);
  storage = result.catch(() => {});
  return result;
}

function invalidate(purge = false) {
  epoch++;
  refreshing = null;
  expiresAt = 0;
  clearApiToken();
  const cleanup = require('./services/storage').clearUserData(purge);
  return Promise.all([cleanup, serialize(() => require('expo-secure-store').deleteItemAsync(key))]);
}

export function clearTokens(rejected) {
  if (rejected && rejected !== apiToken) return;
  return invalidate().catch(() => {});
}

export async function signOut() {
  const saved = serialize(() => require('expo-secure-store').getItemAsync(key));
  const cleanup = invalidate(true);
  const revoke = saved.then(async token => {
    if (token) {
      await require('expo-auth-session').revokeAsync({
        clientId, token, tokenTypeHint: 'refresh_token',
      }, endpoints).catch(() => {});
    }
  });
  await Promise.all([cleanup, revoke]);
}

async function accept(result, generation, previous) {
  const refresh = result.refreshToken || previous;
  if (!refresh || !result.accessToken || !(result.expiresIn > 0)) throw new Error('Invalid session');
  if (generation !== epoch) throw new Error('Session ended');
  require('./services/storage').selectAccount(result.accessToken);
  const store = require('expo-secure-store');
  await serialize(() => store.setItemAsync(key, refresh, {
    keychainAccessible: store.WHEN_UNLOCKED_THIS_DEVICE_ONLY,
  }));
  if (generation !== epoch) throw new Error('Session ended');
  expiresAt = Date.now() + result.expiresIn * 1000;
  setApiToken(result.accessToken);
  return apiToken;
}

export async function signIn() {
  const auth = require('expo-auth-session');
  const generation = epoch;
  const request = new auth.AuthRequest({
    clientId, redirectUri, scopes: ['openid'], usePKCE: true,
    responseType: 'code', prompt: 'login',
  });
  const result = await request.promptAsync(endpoints);
  if (['dismiss', 'cancel'].includes(result.type)) return;
  if (result.type !== 'success' || !result.params.code || !request.codeVerifier) {
    throw new Error('Login failed');
  }
  const tokens = await auth.exchangeCodeAsync({
    clientId, redirectUri, code: result.params.code, extraParams: { code_verifier: request.codeVerifier },
  }, endpoints);
  if (generation !== epoch) throw new Error('Session ended');
  await require('./services/storage').clearUserData(false);
  return accept(tokens, generation);
}

async function renew(generation) {
  const refreshToken = await serialize(() => require('expo-secure-store').getItemAsync(key));
  if (!refreshToken || generation !== epoch) return null;
  try {
    const tokens = await require('expo-auth-session').refreshAsync({ clientId, refreshToken }, endpoints);
    return await accept(tokens, generation, refreshToken);
  } catch (error) {
    if (error.code !== 'invalid_grant' || generation !== epoch) throw error;
    await invalidate();
    return null;
  }
}

export async function hasSavedSession() {
  return Boolean(await serialize(() => require('expo-secure-store').getItemAsync(key)));
}

export function restoreSession() {
  const generation = epoch;
  if (!refreshing) {
    refreshing = renew(generation).finally(() => {
      if (generation === epoch) refreshing = null;
    });
  }
  return refreshing;
}

export async function ensureAccessToken() {
  if (apiToken && (!expiresAt || Date.now() < expiresAt - 30000)) return apiToken;
  if (apiToken && await restoreSession()) return apiToken;
  throw new Error('Authentication required');
}
