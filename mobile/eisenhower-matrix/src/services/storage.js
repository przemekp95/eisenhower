import { toByteArray } from 'base64-js';
import * as Notifications from 'expo-notifications';
import { invalidateUserScope } from './userScope';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { getSampleTasks } from '../utils/taskUtils';
import { normalizeStoredTasks } from '../utils/taskSync';

const TASKS_KEY = 'eisenhower-mobile/tasks';
let suffix = '';

// Partition local data from the TLS token response. Authorization stays server-side.
export function selectAccount(accessToken) {
  const payload = accessToken.split('.')[1];
  const bytes = toByteArray(payload.padEnd(Math.ceil(payload.length / 4) * 4, '='));
  const { iss, tenant_id, sub } = JSON.parse(new TextDecoder().decode(bytes));
  if (!iss || !tenant_id || !sub) throw new Error('Missing account scope');
  const next = '/' + JSON.stringify([iss, tenant_id, sub]);
  if (suffix && suffix !== next) throw new Error('Account changed during refresh');
  suffix = next;
}

const LANGUAGE_KEY = 'eisenhower-mobile/language';
const DELEGATED_TASKS_KEY = 'eisenhower-mobile/delegated-tasks';

export async function loadLanguage() {
  const stored = await AsyncStorage.getItem(LANGUAGE_KEY);
  return stored === 'en' || stored === 'pl' ? stored : 'pl';
}

export async function saveLanguage(language) {
  await AsyncStorage.setItem(LANGUAGE_KEY, language);
}

export async function loadTasks(language) {
  const stored = await AsyncStorage.getItem(TASKS_KEY + suffix);
  if (!stored) {
    return getSampleTasks(language);
  }

  try {
    return normalizeStoredTasks(JSON.parse(stored), language);
  } catch {
    return getSampleTasks(language);
  }
}

const pendingWrites = new Set();

async function saveTaskCache(key, tasks) {
  const pending = AsyncStorage.setItem(key + suffix, JSON.stringify(tasks));
  pendingWrites.add(pending);
  try {
    await pending;
  } finally {
    pendingWrites.delete(pending);
  }
}

export async function saveTasks(tasks) {
  await saveTaskCache(TASKS_KEY, tasks);
}

export async function loadDelegatedTasks(language) {
  const stored = await AsyncStorage.getItem(DELEGATED_TASKS_KEY + suffix);
  if (!stored) return [];
  try {
    return normalizeStoredTasks(JSON.parse(stored), language).map((task) => ({
      ...task,
      delegationRole: 'assignee',
    }));
  } catch {
    return [];
  }
}

export async function saveDelegatedTasks(tasks) {
  await saveTaskCache(DELEGATED_TASKS_KEY, tasks);
}

export async function clearUserData(purge = true) {
  const previous = suffix;
  suffix = '';
  invalidateUserScope();
  await Promise.allSettled([...pendingWrites]);
  await Promise.all([
    purge && AsyncStorage.multiRemove([TASKS_KEY + previous, DELEGATED_TASKS_KEY + previous]),
    Notifications.cancelAllScheduledNotificationsAsync(),
    Notifications.dismissAllNotificationsAsync(),
  ]);
}
