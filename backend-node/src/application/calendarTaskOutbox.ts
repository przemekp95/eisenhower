import type { ClientSession } from 'mongoose';
import { CalendarOutboxModel } from '../models/calendar';
import type { StoredTask, TaskScope } from './taskRepository';

type Snapshot = Pick<StoredTask, '_id' | 'title' | 'revision' | 'lifecycleState' | 'schedule'>;
type Action = 'event_create' | 'event_update' | 'event_delete';

function needsEvent(task: Snapshot) {
  return !!task.schedule && !['archived', 'trashed'].includes(task.lifecycleState);
}

export async function enqueueCalendarTaskEvent(
  session: ClientSession, scope: TaskScope, task: Snapshot, type: Action,
) {
  await CalendarOutboxModel.create([{
    eventId: `task:${task._id}:${type}:${task.revision}`,
    ...scope,
    aggregateId: task._id,
    aggregateRevision: task.revision,
    type,
    payload: {
      taskId: task._id,
      title: task.title,
      lifecycleState: task.lifecycleState,
      schedule: task.schedule ?? null,
    },
    status: 'pending',
  }], { session });
}

// A claimed creation can already have reached Google. Keep the lease and
// serialize changes with ACK by writing the same outbox row in both transactions.
export async function reviseUnboundCreation(
  session: ClientSession, scope: TaskScope, task: Snapshot, allowCreate = false,
) {
  const match = { ...scope, aggregateId: task._id, type: 'event_create' };
  const removed = await CalendarOutboxModel.deleteMany(
    { ...match, status: 'pending', attempts: 0 }, { session },
  );
  const inFlight = await CalendarOutboxModel.updateOne(
    { ...match, status: { $in: ['leased', 'pending'] }, attempts: { $gt: 0 } },
    { $set: { replacement: {
      _id: task._id, revision: task.revision, title: task.title,
      lifecycleState: task.lifecycleState, schedule: task.schedule,
    } } },
    { session },
  );
  if (!inFlight.matchedCount && (allowCreate || removed.deletedCount) && needsEvent(task)) {
    await enqueueCalendarTaskEvent(session, scope, task, 'event_create');
  }
}

export async function reconcileCreation(
  session: ClientSession, scope: TaskScope, task: Snapshot, created: boolean,
) {
  if (needsEvent(task)) {
    await enqueueCalendarTaskEvent(session, scope, task, created ? 'event_update' : 'event_create');
  } else if (created) {
    await enqueueCalendarTaskEvent(session, scope, task, 'event_delete');
  }
}
