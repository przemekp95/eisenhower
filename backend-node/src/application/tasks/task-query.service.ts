import type { AuthPrincipal } from '../../auth';
import {
  StoredTask, TASK_LIFECYCLE_STATES, TaskLifecycleFilter, TaskPage, TaskRepository,
} from '../taskRepository';
import {
  invalidLifecycleFilterError, invalidTaskCursorError, invalidTaskIdError,
  invalidTaskLimitError, taskNotFoundError,
} from './task-query.errors';

const MONGO_ID_PATTERN = /^[a-f0-9]{24}$/i;
export const DEFAULT_TASK_PAGE_LIMIT = 100;
export const MAX_TASK_PAGE_LIMIT = 200;

type CursorField = 'createdAt' | 'delegatedAt';

export interface TaskListQuery {
  limit: number;
  cursor?: string;
  lifecycle: TaskLifecycleFilter;
}

export interface TaskListResult {
  tasks: StoredTask[];
  nextCursor?: string;
}

function ownerScope(principal: AuthPrincipal) {
  return { tenantId: principal.tenantId, ownerId: principal.userId };
}

function principalScope(principal: AuthPrincipal) {
  return { tenantId: principal.tenantId, userId: principal.userId };
}

function validateLifecycle(value: unknown): TaskLifecycleFilter {
  if (
    typeof value !== 'string'
    || (value !== 'all' && !TASK_LIFECYCLE_STATES.includes(value as never))
  ) throw invalidLifecycleFilterError();
  return value as TaskLifecycleFilter;
}

function decodeCursor(value: string | undefined, field: CursorField) {
  if (value === undefined) return undefined;
  if (!value) throw invalidTaskCursorError();
  try {
    const cursor = JSON.parse(Buffer.from(value, 'base64url').toString('utf8')) as Record<string, unknown>;
    const orderedAt = cursor[field];
    if (
      typeof orderedAt !== 'string'
      || Number.isNaN(Date.parse(orderedAt))
      || typeof cursor.id !== 'string'
      || !MONGO_ID_PATTERN.test(cursor.id)
    ) throw invalidTaskCursorError();
    return { orderedAt: new Date(orderedAt), id: cursor.id };
  } catch (error) {
    if (error instanceof Error && error.message === 'Invalid task cursor') throw error;
    throw invalidTaskCursorError();
  }
}

function listResult({ tasks, nextCursor }: TaskPage, field: CursorField): TaskListResult {
  if (!nextCursor) return { tasks };
  const token = { [field]: nextCursor.orderedAt.toISOString(), id: nextCursor.id };
  return { tasks, nextCursor: Buffer.from(JSON.stringify(token)).toString('base64url') };
}

function validateList(query: TaskListQuery) {
  if (!Number.isInteger(query.limit) || query.limit < 1 || query.limit > MAX_TASK_PAGE_LIMIT) {
    throw invalidTaskLimitError();
  }
  return validateLifecycle(query.lifecycle);
}

export class TaskQueryService {
  constructor(private readonly repository: TaskRepository) {}

  async getOwned(principal: AuthPrincipal, id: string) {
    if (!MONGO_ID_PATTERN.test(id)) throw invalidTaskIdError();
    const task = await this.repository.get(ownerScope(principal), id);
    if (!task) throw taskNotFoundError();
    return task;
  }

  async listOwned(principal: AuthPrincipal, query: TaskListQuery): Promise<TaskListResult> {
    const lifecycle = validateList(query);
    const page = await this.repository.listPage(
      ownerScope(principal), query.limit, decodeCursor(query.cursor, 'createdAt'), lifecycle,
    );
    return listResult(page, 'createdAt');
  }

  async listDelegated(principal: AuthPrincipal, query: TaskListQuery): Promise<TaskListResult> {
    const lifecycle = validateList(query);
    const page = await this.repository.listDelegated(
      principalScope(principal), query.limit, lifecycle, decodeCursor(query.cursor, 'delegatedAt'),
    );
    return listResult(page, 'delegatedAt');
  }
}
