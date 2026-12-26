import { createHash, randomBytes, randomUUID } from 'node:crypto';
import {
  CalendarBindingModel,
  CalendarConnectionModel,
  CalendarDomainAuditModel,
  CalendarMutationReceiptModel,
  CalendarOutboxModel,
  CalendarSyncStateModel,
  GoogleOAuthGrantModel,
} from '../models/calendar';
import { TaskModel } from '../models/task';
import {
  decryptGoogleSecret, encryptGoogleSecret, GoogleOAuthConfig, GoogleTokenSet,
} from './googleOAuth';

export interface GoogleProviderResult { providerEventId: string; providerEtag: string }
export interface GoogleChangesResult { events: unknown[]; nextPageToken?: string; nextSyncToken?: string; resetRequired?: boolean }
export interface GoogleEventCandidate {
  id: string;
  etag: string;
  title: string;
  start: string;
  end: string;
  timeZone: string;
}
export interface GoogleCalendarPort {
  refresh(tokens: GoogleTokenSet, config: GoogleOAuthConfig): Promise<GoogleTokenSet>;
  createEvent(input: Record<string, unknown>): Promise<GoogleProviderResult>;
  updateEvent(input: Record<string, unknown>): Promise<GoogleProviderResult>;
  deleteEvent(input: Record<string, unknown>): Promise<GoogleProviderResult>;
  listChanges(input: Record<string, unknown>): Promise<GoogleChangesResult>;
  watch(input: Record<string, unknown>): Promise<{ channelId: string; resourceId: string; expiresAt: Date }>;
  listEvents(input: Record<string, unknown>): Promise<{ events: GoogleEventCandidate[]; nextPageToken?: string }>;
  getEvent(input: Record<string, unknown>): Promise<GoogleEventCandidate>;
}
export interface GoogleCalendarConfig { watchCallbackUrls: string[] }
const MAX_CHANGE_PAGES = 20;
export function loadGoogleCalendarConfig(env: NodeJS.ProcessEnv): GoogleCalendarConfig | null {
  const raw = env.GOOGLE_CALENDAR_WATCH_CALLBACK_URLS?.trim();
  if (!raw) return null;
  const watchCallbackUrls = raw.split(',').map((value) => value.trim()).filter(Boolean);
  if (!watchCallbackUrls.length || watchCallbackUrls.some((value) => {
    const url = new URL(value); return url.protocol !== 'https:' || url.username !== '' || url.password !== '' || url.hash !== '';
  })) throw new Error('Google Calendar watch callback URLs must be exact HTTPS URLs.');
  return { watchCallbackUrls };
}

class GoogleEventNotFound extends Error {}

export class GoogleCalendarHttpAdapter implements GoogleCalendarPort {
  private async request(url: string, init: RequestInit, attempt = 0): Promise<Response> {
    const response = await fetch(url, { ...init, signal: AbortSignal.timeout(10_000) });
    if ((response.status === 429 || response.status >= 500) && attempt < 1) {
      const retrySeconds = Math.min(Number(response.headers.get('retry-after') ?? '0') || 0, 1);
      if (retrySeconds > 0) await new Promise((resolve) => setTimeout(resolve, retrySeconds * 1000));
      return this.request(url, init, attempt + 1);
    }
    return response;
  }

  async refresh(tokens: GoogleTokenSet, config: GoogleOAuthConfig) {
    if (!tokens.refreshToken) throw new Error('google_refresh_token_missing');
    const response = await this.request('https://oauth2.googleapis.com/token', {
      method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams({
        client_id: config.clientId, client_secret: config.clientSecret,
        refresh_token: tokens.refreshToken, grant_type: 'refresh_token',
      }),
    });
    if (!response.ok) throw new Error('google_token_refresh_failed');
    const body = await response.json() as { access_token?: string; expires_in?: number; scope?: string };
    if (!body.access_token) throw new Error('google_token_refresh_incomplete');
    return {
      ...tokens, accessToken: body.access_token,
      expiresAt: new Date(Date.now() + (body.expires_in ?? 3600) * 1000),
      scopes: body.scope ? body.scope.split(/\s+/).filter(Boolean) : tokens.scopes,
    };
  }

  private eventBody(input: Record<string, unknown>) {
    const payload = input.payload as {
      title?: string;
      schedule?: {
        dueAt?: string;
        timeZone?: string;
        remindAt?: string;
        durationMinutes?: number;
      };
    };
    const dueAt = payload.schedule?.dueAt;
    const startMillis = dueAt ? Date.parse(dueAt) : Number.NaN;
    const durationMinutes = payload.schedule?.durationMinutes ?? 30;
    const end = Number.isFinite(startMillis)
      ? new Date(startMillis + durationMinutes * 60_000).toISOString()
      : dueAt;
    const remindMillis = payload.schedule?.remindAt
      ? Date.parse(payload.schedule.remindAt)
      : Number.NaN;
    const reminderMinutes =
      Number.isFinite(startMillis) && Number.isFinite(remindMillis)
        ? Math.max(0, Math.round((startMillis - remindMillis) / 60_000))
        : null;
    return {
      summary: payload.title ?? 'Eisenhower task',
      start: { dateTime: dueAt, timeZone: payload.schedule?.timeZone },
      end: { dateTime: end, timeZone: payload.schedule?.timeZone },
      reminders:
        reminderMinutes === null
          ? { useDefault: true }
          : { useDefault: false, overrides: [{ method: 'popup', minutes: reminderMinutes }] },
    };
  }

  async createEvent(input: Record<string, unknown>) {
    const url = `https://www.googleapis.com/calendar/v3/calendars/${encodeURIComponent(String(input.calendarId))}/events`;
    const response = await this.request(url, {
      method: 'POST', headers: { Authorization: `Bearer ${input.accessToken}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: input.deterministicId, ...this.eventBody(input) }),
    });
    return this.providerResult(response);
  }

  async updateEvent(input: Record<string, unknown>) {
    const url = `https://www.googleapis.com/calendar/v3/calendars/${encodeURIComponent(String(input.calendarId))}/events/${encodeURIComponent(String(input.providerEventId))}`;
    const response = await this.request(url, {
      method: 'PUT', headers: { Authorization: `Bearer ${input.accessToken}`, 'Content-Type': 'application/json', 'If-Match': String(input.providerEtag) },
      body: JSON.stringify(this.eventBody(input)),
    });
    return this.providerResult(response);
  }

  async deleteEvent(input: Record<string, unknown>) {
    const url = `https://www.googleapis.com/calendar/v3/calendars/${encodeURIComponent(String(input.calendarId))}/events/${encodeURIComponent(String(input.providerEventId))}`;
    const response = await this.request(url, { method: 'DELETE', headers: { Authorization: `Bearer ${input.accessToken}`, 'If-Match': String(input.providerEtag) } });
    if (!response.ok) throw new Error('google_calendar_delete_failed');
    return { providerEventId: String(input.providerEventId), providerEtag: String(input.providerEtag) };
  }

  async listChanges(input: Record<string, unknown>) {
    const url = new URL(`https://www.googleapis.com/calendar/v3/calendars/${encodeURIComponent(String(input.calendarId))}/events`);
    if (input.pageToken) url.searchParams.set('pageToken', String(input.pageToken));
    if (input.syncToken) url.searchParams.set('syncToken', String(input.syncToken));
    const response = await this.request(url.toString(), { headers: { Authorization: `Bearer ${input.accessToken}` } });
    if (response.status === 410) return { events: [], resetRequired: true };
    if (!response.ok) throw new Error('google_calendar_changes_failed');
    const body = await response.json() as { items?: unknown[]; nextPageToken?: string; nextSyncToken?: string };
    return { events: body.items ?? [], ...(body.nextPageToken ? { nextPageToken: body.nextPageToken } : {}), ...(body.nextSyncToken ? { nextSyncToken: body.nextSyncToken } : {}) };
  }

  async watch(input: Record<string, unknown>) {
    const url = `https://www.googleapis.com/calendar/v3/calendars/${encodeURIComponent(String(input.calendarId))}/events/watch`;
    const response = await this.request(url, {
      method: 'POST', headers: { Authorization: `Bearer ${input.accessToken}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: input.channelId, type: 'web_hook', address: input.address, token: input.channelToken }),
    });
    if (!response.ok) throw new Error('google_calendar_watch_failed');
    const body = await response.json() as { id?: string; resourceId?: string; expiration?: string };
    if (!body.id || !body.resourceId || !body.expiration) throw new Error('google_calendar_watch_incomplete');
    return { channelId: body.id, resourceId: body.resourceId, expiresAt: new Date(Number(body.expiration)) };
  }

  private eventCandidate(value: unknown): GoogleEventCandidate {
    const event = value as {
      id?: string;
      etag?: string;
      summary?: string;
      start?: { dateTime?: string; timeZone?: string };
      end?: { dateTime?: string; timeZone?: string };
    };
    if (!event.id || !event.etag || !event.start?.dateTime || !event.end?.dateTime) {
      throw new Error('google_calendar_event_unsupported');
    }
    return {
      id: event.id,
      etag: event.etag,
      title: event.summary?.trim() || 'Google Calendar event',
      start: event.start.dateTime,
      end: event.end.dateTime,
      timeZone: event.start.timeZone || event.end.timeZone || 'UTC',
    };
  }

  async listEvents(input: Record<string, unknown>) {
    const url = new URL(
      `https://www.googleapis.com/calendar/v3/calendars/${encodeURIComponent(String(input.calendarId))}/events`,
    );
    url.searchParams.set('singleEvents', 'true');
    url.searchParams.set('orderBy', 'startTime');
    url.searchParams.set('maxResults', '50');
    if (input.timeMin) url.searchParams.set('timeMin', String(input.timeMin));
    if (input.timeMax) url.searchParams.set('timeMax', String(input.timeMax));
    if (input.pageToken) url.searchParams.set('pageToken', String(input.pageToken));
    const response = await this.request(url.toString(), {
      headers: { Authorization: `Bearer ${input.accessToken}` },
    });
    if (!response.ok) throw new Error('google_calendar_events_failed');
    const body = (await response.json()) as { items?: unknown[]; nextPageToken?: string };
    const events = (body.items ?? []).flatMap((event) => {
      try {
        return [this.eventCandidate(event)];
      } catch {
        return [];
      }
    });
    return { events, ...(body.nextPageToken ? { nextPageToken: body.nextPageToken } : {}) };
  }

  async getEvent(input: Record<string, unknown>) {
    const url = `https://www.googleapis.com/calendar/v3/calendars/${encodeURIComponent(String(input.calendarId))}/events/${encodeURIComponent(String(input.providerEventId))}`;
    const response = await this.request(url, {
      headers: { Authorization: `Bearer ${input.accessToken}` },
    });
    if (response.status === 404) throw new GoogleEventNotFound('google_calendar_event_failed');
    if (!response.ok) throw new Error('google_calendar_event_failed');
    return this.eventCandidate(await response.json());
  }

  private async providerResult(response: Response) {
    if (!response.ok) throw new Error('google_calendar_write_failed');
    const body = await response.json() as { id?: string; etag?: string };
    if (!body.id || !body.etag) throw new Error('google_calendar_write_incomplete');
    return { providerEventId: body.id, providerEtag: body.etag };
  }
}

export class GoogleCalendarService {
  constructor(
    private readonly oauth: GoogleOAuthConfig,
    private readonly config: GoogleCalendarConfig,
    private readonly port: GoogleCalendarPort,
  ) {
    if (config.watchCallbackUrls.some((value) => new URL(value).protocol !== 'https:')) {
      throw new Error('Google Calendar watch callbacks must use HTTPS.');
    }
  }

  private async resolveConnection(id: string) {
    const connection = await CalendarConnectionModel.findOne({ _id: id, status: 'active' });
    if (!connection || !/^oauth-grant:[a-f0-9]{24}$/.test(connection.credentialRef)) {
      throw new Error('calendar_connection_unavailable');
    }
    const grantId = connection.credentialRef.slice('oauth-grant:'.length);
    const grant = await GoogleOAuthGrantModel.findOne({
      _id: grantId, tenantId: connection.tenantId, ownerId: connection.ownerId, status: 'active',
    }).select('+tokenCiphertext +tokenIv +tokenTag');
    if (!grant) throw new Error('calendar_grant_unavailable');
    const key = this.oauth.encryptionKeys[grant.keyVersion];
    if (!key) throw new Error('calendar_grant_key_unavailable');
    let tokens = decryptGoogleSecret<GoogleTokenSet>(key, {
      ciphertext: grant.tokenCiphertext, iv: grant.tokenIv, tag: grant.tokenTag,
    }, `google-oauth-token-v1\0${grant.tenantId}\0${grant.ownerId}\0${grant.googleSubject}`);
    tokens.expiresAt = new Date(tokens.expiresAt);
    if (tokens.expiresAt.getTime() <= Date.now() + 30_000) {
      tokens = await this.port.refresh(tokens, this.oauth);
      const sealed = encryptGoogleSecret(
        key, tokens,
        `google-oauth-token-v1\0${grant.tenantId}\0${grant.ownerId}\0${grant.googleSubject}`,
      );
      grant.tokenCiphertext = sealed.ciphertext; grant.tokenIv = sealed.iv; grant.tokenTag = sealed.tag;
      await grant.save();
    }
    return { connection, tokens };
  }

  private scheduleFromEvent(event: GoogleEventCandidate) {
    const start = Date.parse(event.start);
    const end = Date.parse(event.end);
    if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) {
      throw new Error('google_calendar_event_interval_invalid');
    }
    return {
      dueAt: new Date(start),
      timeZone: event.timeZone,
      durationMinutes: Math.min(1440, Math.max(5, Math.round((end - start) / 60_000))),
    };
  }

  async candidateEvents(connectionId: string, window: { timeMin: string; timeMax: string; pageToken?: string }) {
    const resolved = await this.resolveConnection(connectionId);
    return this.port.listEvents({
      accessToken: resolved.tokens.accessToken,
      calendarId: resolved.connection.calendarId,
      ...window,
    });
  }

  async previewLink(scope: { tenantId: string; ownerId: string }, taskId: string, providerEventId: string) {
    const connection = await CalendarConnectionModel.findOne({ ...scope, status: 'active' });
    const task = await TaskModel.findOne({ _id: taskId, ...scope }).lean();
    if (!connection || !task) throw new Error('calendar_link_target_unavailable');
    if (await CalendarBindingModel.exists({ ...scope, $or: [{ taskId }, { connectionId: connection._id, providerEventId }] })) {
      throw new Error('calendar_link_not_unique');
    }
    const resolved = await this.resolveConnection(connection.id);
    const event = await this.port.getEvent({
      accessToken: resolved.tokens.accessToken,
      calendarId: connection.calendarId,
      providerEventId,
    });
    const schedule = this.scheduleFromEvent(event);
    return {
      task: { id: taskId, title: task.title, revision: task.revision ?? 0, schedule: task.schedule ?? null },
      event,
      googleToEisenhower: { title: event.title, schedule },
      eisenhowerToGoogle: { title: task.title, schedule: task.schedule ?? null },
    };
  }

  async linkExisting(command: {
    tenantId: string;
    ownerId: string;
    actorId: string;
    operationId: string;
    taskId: string;
    expectedTaskRevision: number;
    providerEventId: string;
    providerEtag: string;
    direction: 'google_to_eisenhower' | 'eisenhower_to_google';
  }) {
    const scope = { tenantId: command.tenantId, ownerId: command.ownerId };
    const digest = createHash('sha256').update(JSON.stringify(command)).digest('hex');
    const receipt = await CalendarMutationReceiptModel.findOne({ ...scope, operationId: command.operationId }).lean();
    if (receipt) {
      if (receipt.fingerprint !== digest) throw new Error('calendar_operation_reused');
      return receipt.result;
    }
    const connection = await CalendarConnectionModel.findOne({ ...scope, status: 'active' });
    if (!connection) throw new Error('calendar_link_target_unavailable');
    const resolved = await this.resolveConnection(connection.id);
    const event = await this.port.getEvent({
      accessToken: resolved.tokens.accessToken,
      calendarId: connection.calendarId,
      providerEventId: command.providerEventId,
    });
    if (event.etag !== command.providerEtag) throw new Error('calendar_provider_revision_mismatch');

    const session = await CalendarConnectionModel.startSession();
    let result: Record<string, unknown> | undefined;
    try {
      await session.withTransaction(async () => {
        const task = await TaskModel.findOne({ _id: command.taskId, ...scope }).session(session);
        if (!task) throw new Error('calendar_link_target_unavailable');
        if ((task.revision ?? 0) !== command.expectedTaskRevision) throw new Error('calendar_task_revision_mismatch');
        if (await CalendarBindingModel.exists({
          ...scope,
          $or: [{ taskId: task._id }, { connectionId: connection._id, providerEventId: event.id }],
        }).session(session)) throw new Error('calendar_link_not_unique');

        if (command.direction === 'google_to_eisenhower') {
          task.title = event.title;
          task.schedule = this.scheduleFromEvent(event);
          task.revision = (task.revision ?? 0) + 1;
          await task.save({ session });
        }
        await CalendarBindingModel.create([{
          ...scope,
          connectionId: connection._id,
          taskId: task._id,
          providerEventId: event.id,
          providerEtag: event.etag,
          lastTaskRevision: task.revision ?? 0,
          lastProviderRevision: event.etag,
        }], { session });
        if (command.direction === 'eisenhower_to_google') {
          if (!task.schedule) throw new Error('calendar_link_schedule_missing');
          await CalendarOutboxModel.create([{
            eventId: `manual-link:${command.operationId}`,
            ...scope,
            aggregateId: task.id,
            aggregateRevision: task.revision ?? 0,
            type: 'event_update',
            payload: { taskId: task.id, title: task.title, schedule: task.schedule },
            status: 'pending',
          }], { session });
        }
        result = { outcome: 'linked', taskId: task.id, taskRevision: task.revision ?? 0 };
        await CalendarMutationReceiptModel.create([{
          ...scope, operationId: command.operationId, fingerprint: digest, outcome: 'linked', result,
        }], { session });
        await CalendarDomainAuditModel.create([{
          eventId: `manual-link:${command.operationId}`,
          ...scope, actorId: command.actorId, action: 'calendar.binding.create', outcome: command.direction,
          resourceId: task.id, beforeRevision: command.expectedTaskRevision, afterRevision: task.revision ?? 0,
        }], { session });
      });
      if (!result) throw new Error('calendar_link_incomplete');
      return result;
    } finally {
      await session.endSession();
    }
  }

  async importSelected(command: {
    tenantId: string;
    ownerId: string;
    actorId: string;
    operationId: string;
    providerEventIds: string[];
  }) {
    const scope = { tenantId: command.tenantId, ownerId: command.ownerId };
    const connection = await CalendarConnectionModel.findOne({ ...scope, status: 'active' });
    if (!connection) throw new Error('calendar_connection_unavailable');
    const resolved = await this.resolveConnection(connection.id);
    const results = [];
    for (const providerEventId of command.providerEventIds) {
      const itemOperationId = `${command.operationId}:${createHash('sha256').update(providerEventId).digest('hex').slice(0, 16)}`;
      try {
        const existing = await CalendarMutationReceiptModel.findOne({ ...scope, operationId: itemOperationId }).lean();
        if (existing) {
          results.push(existing.result);
          continue;
        }
        const event = await this.port.getEvent({
          accessToken: resolved.tokens.accessToken,
          calendarId: connection.calendarId,
          providerEventId,
        });
        if (await CalendarBindingModel.exists({ ...scope, connectionId: connection._id, providerEventId: event.id })) {
          results.push({ providerEventId, status: 'duplicate' });
          continue;
        }
        const session = await CalendarConnectionModel.startSession();
        try {
          await session.withTransaction(async () => {
            const [task] = await TaskModel.create([{
              ...scope, title: event.title, description: '', urgent: false, important: false,
              schedule: this.scheduleFromEvent(event),
            }], { session });
            await CalendarBindingModel.create([{
              ...scope, connectionId: connection._id, taskId: task._id,
              providerEventId: event.id, providerEtag: event.etag,
              lastTaskRevision: task.revision ?? 0, lastProviderRevision: event.etag,
            }], { session });
            const result = { providerEventId, status: 'imported', taskId: task.id };
            await CalendarMutationReceiptModel.create([{
              ...scope, operationId: itemOperationId,
              fingerprint: createHash('sha256').update(JSON.stringify({ ...command, providerEventId })).digest('hex'),
              outcome: 'imported', result,
            }], { session });
            results.push(result);
          });
        } finally {
          await session.endSession();
        }
      } catch (error) {
        results.push({ providerEventId, status: 'failed', error: error instanceof Error ? error.message : 'unknown' });
      }
    }
    return { results };
  }

  async outbound(eventId: string) {
    const event = await CalendarOutboxModel.findOne({ eventId });
    if (!event || !['event_create', 'event_update', 'event_delete'].includes(event.type)) {
      throw new Error('calendar_outbox_event_unavailable');
    }
    // A worker can lose its response after the provider has succeeded.
    if (event.providerReceipt) return event.providerReceipt as GoogleProviderResult & { connectionId: string };
    if (event.replacement && !event.creationTarget) return { superseded: true };
    const connection = await CalendarConnectionModel.findOne({ tenantId: event.tenantId, ownerId: event.ownerId, status: 'active' });
    if (!connection) throw new Error('calendar_connection_unavailable');
    const resolved = await this.resolveConnection(connection.id);
    const common = { accessToken: resolved.tokens.accessToken, calendarId: connection.calendarId, payload: event.payload };
    let result: GoogleProviderResult;
    if (event.type === 'event_create') {
      const deterministicId = createHash('sha256').update(`eisenhower:${event.aggregateId}`).digest('hex').slice(0, 32);
      const target = createHash('sha256').update(JSON.stringify([
        event.tenantId, event.ownerId, connection.id, connection.calendarId, resolved.tokens.googleSubject,
      ])).digest('hex');
      if (event.creationTarget) {
        if (event.creationTarget !== target) throw new Error('calendar_creation_target_mismatch');
        // A failed POST may have reached Google. Recover its identity and etag before
        // acknowledgement decides whether the latest schedule needs an update or deletion.
        try {
          const existing = await this.port.getEvent({ ...common, providerEventId: deterministicId });
          if (existing.id !== deterministicId || !existing.etag) throw new Error('calendar_event_mismatch');
          result = { providerEventId: existing.id, providerEtag: existing.etag };
        } catch (error) {
          if (!(error instanceof GoogleEventNotFound)) throw error;
          if (event.replacement) return { superseded: true };
          result = await this.port.createEvent({ ...common, deterministicId });
        }
      } else {
        const marked = await CalendarOutboxModel.updateOne(
          { _id: event._id, status: event.status, leaseId: event.leaseId,
            creationTarget: { $exists: false }, replacement: { $exists: false } },
          { $set: { creationTarget: target } },
        );
        if (!marked.matchedCount) throw new Error('calendar_outbox_event_unavailable');
        result = await this.port.createEvent({ ...common, deterministicId });
      }
    } else {
      const binding = await CalendarBindingModel.findOne({ tenantId: event.tenantId, ownerId: event.ownerId, taskId: event.aggregateId });
      if (!binding || binding.connectionId.toString() !== connection.id) throw new Error('calendar_binding_unavailable');
      const input = { ...common, providerEventId: binding.providerEventId, providerEtag: binding.providerEtag };
      result = event.type === 'event_update' ? await this.port.updateEvent(input) : await this.port.deleteEvent(input);
    }
    const receipt = { ...result, connectionId: connection.id };
    if (event.type === 'event_create' && event.status === 'leased') {
      await CalendarOutboxModel.updateOne(
        { _id: event._id, status: 'leased', leaseId: event.leaseId },
        { $set: { providerReceipt: receipt } },
      );
    }
    return receipt;
  }

  async changes(connectionId: string, checkpoint: string) {
    const resolved = await this.resolveConnection(connectionId);
    const state = await CalendarSyncStateModel.findOne({ connectionId, tenantId: resolved.connection.tenantId, ownerId: resolved.connection.ownerId });
    const authoritative = state?.pageToken ?? state?.syncToken ?? 'full-resync';
    if (!authoritative || checkpoint !== authoritative) throw new Error('calendar_checkpoint_mismatch');
    const baseline = checkpoint === 'full-resync';
    const events: unknown[] = [];
    let pageToken = state?.pageToken;
    const syncToken = state?.syncToken;
    for (let page = 0; page < MAX_CHANGE_PAGES; page += 1) {
      const result = await this.port.listChanges({
        accessToken: resolved.tokens.accessToken,
        calendarId: resolved.connection.calendarId,
        ...(pageToken ? { pageToken } : syncToken ? { syncToken } : {}),
      });
      if (result.resetRequired) return { events: [], resetRequired: true };
      if (!baseline) events.push(...result.events);
      if (result.nextPageToken) {
        pageToken = result.nextPageToken;
        continue;
      }
      if (!result.nextSyncToken) throw new Error('google_calendar_changes_checkpoint_missing');
      return { events, nextSyncToken: result.nextSyncToken };
    }
    throw new Error('google_calendar_changes_page_limit_exceeded');
  }

  async watch(connectionId: string, address: string) {
    if (!this.config.watchCallbackUrls.includes(address)) throw new Error('calendar_watch_address_denied');
    const resolved = await this.resolveConnection(connectionId);
    const channelId = randomUUID();
    const channelToken = randomBytes(32).toString('base64url');
    const result = await this.port.watch({
      accessToken: resolved.tokens.accessToken, calendarId: resolved.connection.calendarId,
      address, channelId, channelToken,
    });
    return {
      channelId: result.channelId,
      resourceId: result.resourceId,
      expiresAt: result.expiresAt.toISOString(),
      verificationHash: createHash('sha256').update(channelToken).digest('hex'),
    };
  }

  async registerWatch(connectionId: string, address = this.config.watchCallbackUrls[0]) {
    const watch = await this.watch(connectionId, address);
    const connection = await CalendarConnectionModel.findById(connectionId).lean();
    if (!connection) throw new Error('calendar_connection_unavailable');
    await CalendarSyncStateModel.findOneAndUpdate(
      { tenantId: connection.tenantId, ownerId: connection.ownerId, connectionId },
      { $set: { watch } },
      { upsert: true, setDefaultsOnInsert: true },
    );
    return watch;
  }
}
