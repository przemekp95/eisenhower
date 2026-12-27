import * as Notifications from 'expo-notifications';
import { invalidateUserScope } from './userScope';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { getSampleTasks } from '../utils/taskUtils';
import { normalizeStoredTasks } from '../utils/taskSync';

const TASKS_KEY = 'eisenhower-mobile/tasks';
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
  const stored = await AsyncStorage.getItem(TASKS_KEY);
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
  const pending = AsyncStorage.setItem(key, JSON.stringify(tasks));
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
  const stored = await AsyncStorage.getItem(DELEGATED_TASKS_KEY);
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

export async function clearUserData() {
  invalidateUserScope();
  await Promise.allSettled([...pendingWrites]);
  await Promise.all([
    AsyncStorage.multiRemove([TASKS_KEY, DELEGATED_TASKS_KEY]),
    Notifications.cancelAllScheduledNotificationsAsync(),
    Notifications.dismissAllNotificationsAsync(),
  ]);
}
