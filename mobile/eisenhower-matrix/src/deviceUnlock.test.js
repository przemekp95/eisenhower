import * as device from 'expo-local-authentication';
import * as store from 'expo-secure-store';
import { hasSavedSession } from './authSession';
import { unlockDevice } from './deviceUnlock';

jest.mock('expo-local-authentication', () => ({
  authenticateAsync: jest.fn(),
}));
jest.mock('expo-secure-store', () => ({ getItemAsync: jest.fn() }));

it('checks for a saved credential without renewing it or exposing its value', async () => {
  store.getItemAsync.mockResolvedValueOnce(null).mockResolvedValueOnce('saved');
  expect(await hasSavedSession()).toBe(false);
  expect(await hasSavedSession()).toBe(true);
});

it.each([
  [{ success: true }, true],
  [{ success: false, error: 'user_cancel' }, false],
  [{ success: false, error: 'not_enrolled' }, 'unavailable'],
  [{ success: false, error: 'passcode_not_set' }, 'unavailable'],
  [{ success: false, error: 'lockout' }, false],
])('accepts only system success and allows device credentials %j', async (result, expected) => {
  device.authenticateAsync.mockResolvedValueOnce(result);
  expect(await unlockDevice('pl')).toBe(expected);
  expect(device.authenticateAsync).toHaveBeenLastCalledWith(expect.objectContaining({
    disableDeviceFallback: false, promptMessage: 'Odblokuj Eisenhower Matrix',
  }));
});

it('stays locked on native errors', async () => {
  device.authenticateAsync.mockRejectedValueOnce(new Error('activity lost'));
  expect(await unlockDevice('en')).toBe(false);
});
