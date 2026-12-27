import { renderHook, waitFor, act } from '@testing-library/react-native';
import useTaskSyncController from './useTaskSyncController';
import { invalidateUserScope } from '../services/userScope';
import * as tasks from '../services/tasks';
import * as storage from '../services/storage';

jest.mock('../services/media', () => ({}));
jest.mock('../services/ai', () => ({ fetchAICapabilities: async () => ({}) }));
jest.mock('../services/reminders', () => ({ resyncTaskReminders: async tasks => tasks }));
jest.mock('../services/tasks', () => ({
  fetchRemoteTasks: jest.fn(), fetchRemoteDelegatedTasks: async () => [],
  createRemoteTask: jest.fn(),
}));
jest.mock('../services/storage', () => ({
  loadLanguage: async () => 'en', loadTasks: async () => [{
    id: 'local-1', title: 'Private', syncState: 'pending_create', clientOperationId: 'draft',
  }],
  loadDelegatedTasks: async () => [],
  saveTasks: jest.fn(), saveDelegatedTasks: jest.fn(),
}));

it('never replays pending creates or restores the previous cache after a session change', async () => {
  let finish;
  const response = new Promise(resolve => { finish = resolve; });
  tasks.fetchRemoteTasks.mockReturnValue(response);
  const hook = await renderHook(() => useTaskSyncController());
  await waitFor(() => expect(tasks.fetchRemoteTasks).toHaveBeenCalled());
  invalidateUserScope();
  await hook.unmount();
  await act(async () => { finish([]); await response; });
  expect(tasks.createRemoteTask).not.toHaveBeenCalled();
  expect(storage.saveTasks).not.toHaveBeenCalled();
  expect(storage.saveDelegatedTasks).not.toHaveBeenCalled();
});
