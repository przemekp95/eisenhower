import AsyncStorage from '@react-native-async-storage/async-storage';
import * as Notifications from 'expo-notifications';
import { clearTokens, ensureAccessToken } from '../authSession';
import { fetchRemoteTasks, fetchRemoteDelegatedTasks } from './tasks';
import { fetchAICapabilities } from './ai';
import { clearUserData, saveTasks, saveLanguage, saveDelegatedTasks } from './storage';

jest.mock('../authSession', () => ({
  ensureAccessToken: jest.fn(), getAccessToken: () => 'expired', clearTokens: jest.fn(),
}));
jest.mock('expo-notifications', () => ({
  cancelAllScheduledNotificationsAsync: jest.fn(),
  dismissAllNotificationsAsync: jest.fn(),
}));

beforeEach(() => {
  jest.clearAllMocks();
  global.fetch = jest.fn();
  ensureAccessToken.mockResolvedValue('fresh');
});

it.each([fetchRemoteTasks, fetchRemoteDelegatedTasks, fetchAICapabilities])(
  'uses a refreshed bearer and invalidates only the rejected credential for %p', async (request) => {
    global.fetch.mockResolvedValue({ ok: false, status: 401 });
    await expect(request()).rejects.toThrow();
    expect(global.fetch).toHaveBeenCalledTimes(1);
    expect(global.fetch.mock.calls[0][1].headers.Authorization).toBe('Bearer fresh');
    expect(clearTokens).toHaveBeenCalledWith('fresh');
  },
);

it('does not send an anonymous request if refresh fails', async () => {
  ensureAccessToken.mockRejectedValueOnce(new Error('signed out'));
  await expect(fetchRemoteTasks()).rejects.toThrow('signed out');
  expect(global.fetch).not.toHaveBeenCalled();
});

it('does not continue pagination after logout during response decoding', async () => {
  global.fetch.mockResolvedValue({
    ok: true, status: 200,
    headers: { get: name => name === 'x-next-cursor' ? 'more' : 'application/json' },
    json: async () => { await clearUserData(); return []; },
  });
  await expect(fetchRemoteTasks()).rejects.toThrow('Session changed');
  expect(global.fetch).toHaveBeenCalledTimes(1);
});

it('purges both task caches and private notifications after outstanding writes', async () => {
  await saveLanguage('en');
  await saveDelegatedTasks([{ id: 'delegated' }]);
  let release;
  const write = new Promise(resolve => { release = resolve; });
  AsyncStorage.setItem.mockImplementationOnce(async () => {
    await write;
    await AsyncStorage.setItem('eisenhower-mobile/tasks', 'late');
  });
  const pending = saveTasks([{ id: 'owned' }]);
  const logout = clearUserData();
  release();
  await Promise.all([pending, logout]);
  expect(await AsyncStorage.getItem('eisenhower-mobile/tasks')).toBeNull();
  expect(await AsyncStorage.getItem('eisenhower-mobile/delegated-tasks')).toBeNull();
  expect(await AsyncStorage.getItem('eisenhower-mobile/language')).toBe('en');
  expect(Notifications.cancelAllScheduledNotificationsAsync).toHaveBeenCalled();
  expect(Notifications.dismissAllNotificationsAsync).toHaveBeenCalled();
});

it('abandons a refresh resolving after logout', async () => {
  ensureAccessToken.mockImplementationOnce(async () => {
    await clearUserData();
    return 'old';
  });
  await expect(fetchRemoteTasks()).rejects.toThrow('Session changed');
  expect(global.fetch).not.toHaveBeenCalled();
});

it('ignores a 401 arriving after a user switch', async () => {
  global.fetch.mockImplementationOnce(async () => {
    await clearUserData();
    return { status: 401 };
  });
  await expect(fetchRemoteTasks()).rejects.toThrow('Session changed');
  expect(clearTokens).not.toHaveBeenCalled();
});
