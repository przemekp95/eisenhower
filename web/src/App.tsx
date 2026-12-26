import { FormEvent, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import LanguageSwitcher from './components/LanguageSwitcher';
import Matrix from './components/Matrix';
import CalendarSyncPanel from './components/CalendarSyncPanel';
import AccountSecurityPanel from './components/AccountSecurityPanel';
import {
  clearTokens,
  getAccessRejection,
  getApiToken,
  setApiToken,
  subscribeToApiToken,
} from './authSession';
import { LanguageProvider, useLanguage } from './i18n/LanguageContext';
import type { TranslationKey } from './i18n/translations';
import { replaceTaskById } from './lib/uiState';
import { runtimeConfig } from './config';
import {
  beginOidcLogin,
  completeOidcLogin,
  resetOidcLoginAttempt,
  type OidcRuntimeConfig,
} from './oidcSession';
import {
  createTask,
  deleteTask,
  getDelegatedTasks,
  getTasks,
  transitionTaskDelegation,
  transitionTaskLifecycle,
  updateTask,
  updateTaskDelegation,
  updateTaskSchedule,
} from './services/api';
import type {
  Task,
  TaskDelegationAssignment,
  TaskDelegationStatus,
  TaskInput,
  TaskLifecycleAction,
  TaskLifecycleFilter,
  TaskSchedule,
  TaskView,
} from './types';

type LoadState = 'loading' | 'ready' | 'offline' | 'error';
type AppSection = 'tasks' | 'integrations' | 'account';
type RequestError = Error & { status?: number; code?: string };

function safeMessage(
  issue: unknown,
  kind: 'load' | 'save',
  translate: (key: TranslationKey) => string
) {
  const requestError = issue as RequestError;

  if (requestError?.status === 412) return translate('status.conflict');
  if (requestError?.status === 401) return translate('auth.rejected');
  if (requestError?.status === 403) return translate('status.forbidden');
  if (
    issue instanceof TypeError ||
    requestError?.status === 0 ||
    (typeof navigator !== 'undefined' && navigator.onLine === false)
  ) {
    return translate('status.offline');
  }

  return translate(kind === 'load' ? 'status.loadError' : 'status.saveError');
}

function oidcConfig(): OidcRuntimeConfig | null {
  if (!runtimeConfig.oidcIssuer || !runtimeConfig.oidcClientId || !runtimeConfig.oidcRedirectUri) {
    return null;
  }
  return {
    issuer: runtimeConfig.oidcIssuer,
    clientId: runtimeConfig.oidcClientId,
    redirectUri: runtimeConfig.oidcRedirectUri,
    scopes: runtimeConfig.oidcScopes,
  };
}

type CredentialGateProps =
  { mode: 'manual'; onOidcRetry?: never } | { mode: 'oidc-retry'; onOidcRetry: () => void };

function CredentialGate({ mode, onOidcRetry }: CredentialGateProps) {
  const { t } = useLanguage();
  const [code, setCode] = useState('');
  const inputRef = useRef<HTMLInputElement>(null);
  const rejected = getAccessRejection() === 'rejected';

  useEffect(() => {
    if (mode === 'manual') inputRef.current?.focus();
  }, [mode]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!code.trim()) return;
    setApiToken(code);
    setCode('');
  };

  return (
    <main className="min-h-screen bg-slate-950 px-4 py-6 text-white sm:grid sm:place-items-center">
      <div className="mx-auto w-full max-w-md">
        <div className="mb-5 flex justify-end">
          <LanguageSwitcher />
        </div>
        {mode === 'oidc-retry' ? (
          <section className="rounded-3xl border border-white/10 bg-slate-900 p-6 shadow-2xl sm:p-8">
            <p className="text-sm font-semibold text-emerald-300">{t('auth.welcome')}</p>
            <h1 className="mt-2 text-3xl font-semibold tracking-tight">
              {t('auth.oidcRetryTitle')}
            </h1>
            <p
              role="alert"
              className="mt-4 rounded-xl border border-red-300/30 bg-red-950/50 p-3 text-sm leading-6 text-red-100"
            >
              {t('auth.oidcRetryHelp')}
            </p>
            <button
              type="button"
              onClick={onOidcRetry}
              className="mt-5 min-h-12 w-full rounded-xl bg-cyan-300 px-4 py-3 font-semibold text-slate-950 transition hover:bg-cyan-200"
            >
              {t('auth.oidcRetryAction')}
            </button>
          </section>
        ) : (
          <form
            onSubmit={submit}
            aria-describedby="access-code-help"
            className="rounded-3xl border border-white/10 bg-slate-900 p-6 shadow-2xl sm:p-8"
          >
            <p className="text-sm font-semibold text-emerald-300">{t('auth.welcome')}</p>
            <h1 className="mt-2 text-3xl font-semibold tracking-tight">{t('app.title')}</h1>
            <p id="access-code-help" className="mt-3 text-sm leading-6 text-slate-300">
              {t('auth.help')}
            </p>
            {rejected ? (
              <p
                role="alert"
                className="mt-4 rounded-xl border border-red-300/30 bg-red-950/50 p-3 text-sm text-red-100"
              >
                {t('auth.rejected')}
              </p>
            ) : null}
            <label htmlFor="access-code" className="mt-6 block text-sm font-medium">
              {t('auth.code')}
            </label>
            <input
              ref={inputRef}
              id="access-code"
              type="password"
              autoComplete="off"
              value={code}
              required
              onChange={(event) => setCode(event.target.value)}
              className="mt-2 min-h-12 w-full rounded-xl border border-white/20 bg-slate-950 px-4 py-3 outline-none focus:border-cyan-300 focus:ring-2 focus:ring-cyan-300/30"
            />
            <button
              type="submit"
              disabled={!code.trim()}
              className="mt-5 min-h-12 w-full rounded-xl bg-cyan-300 px-4 py-3 font-semibold text-slate-950 transition hover:bg-cyan-200 disabled:cursor-not-allowed disabled:opacity-40"
            >
              {t('auth.enter')}
            </button>
            <p className="mt-4 text-xs leading-5 text-slate-400">{t('auth.memoryOnly')}</p>
          </form>
        )}
      </div>
    </main>
  );
}

function AppContent() {
  const { t } = useLanguage();
  const [tasks, setTasks] = useState<Task[]>([]);
  const [loadState, setLoadState] = useState<LoadState>('loading');
  const [loadError, setLoadError] = useState('');
  const [lastSyncedAt, setLastSyncedAt] = useState(() => new Date());
  const [lifecycleFilter, setLifecycleFilter] = useState<TaskLifecycleFilter>('active');
  const [taskView, setTaskView] = useState<TaskView>('owned');
  const [activeSection, setActiveSection] = useState<AppSection>('tasks');

  const activeScope = useRef<string | null>(null);
  const pendingWrites = useRef<Set<string> | null>(null);
  const currentLoad = useRef<AbortController | null>(null);
  const loadTasks = async (
    filter: TaskLifecycleFilter = lifecycleFilter,
    view: TaskView = taskView
  ) => {
    currentLoad.current?.abort();
    currentLoad.current = new AbortController();
    const { signal } = currentLoad.current;
    const scope = JSON.stringify([view, filter]);
    const refreshing = activeScope.current === scope;
    activeScope.current = scope;
    const writes = new Set<string>();
    pendingWrites.current = writes;
    if (!refreshing) setTasks([]);
    setLoadState('loading');
    setLoadError('');
    try {
      const list = view === 'delegated' ? getDelegatedTasks : getTasks;
      let received = 0;
      // Append only unread rows so late responses cannot undo local edits or deletes.
      const append = (page: Task[]) => {
        setTasks((current) => {
          const ids = new Set(current.map((task) => task._id));
          return [...current, ...page.filter((task) => !ids.has(task._id))];
        });
      };
      const nextTasks = await list(filter, {
        signal,
        onPage(page, hasMore) {
          if (signal.aborted || refreshing || !hasMore) return;
          append(page);
          received += page.length;
        },
      });
      if (signal.aborted) return;
      if (refreshing) {
        // Keep the previous board until the whole refresh succeeds. A newer
        // write (including a deletion) wins over this request's snapshot.
        setTasks((current) => [
          ...current.filter((task) => writes.has(task._id)),
          ...nextTasks.filter((task) => !writes.has(task._id)),
        ]);
      } else {
        append(nextTasks.slice(received));
      }
      setLastSyncedAt(new Date());
      setLoadState('ready');
    } catch (issue) {
      if (signal.aborted) return;
      const status = (issue as RequestError | null)?.status;
      if (status === 401 || status === 403) {
        activeScope.current = null;
        setTasks([]);
      }
      const message = safeMessage(issue, 'load', t);
      setLoadError(message);
      setLoadState(message === t('status.offline') ? 'offline' : 'error');
    } finally {
      if (pendingWrites.current === writes) pendingWrites.current = null;
    }
  };

  useEffect(() => {
    void loadTasks(lifecycleFilter, taskView);
    return () => currentLoad.current?.abort();
  }, [lifecycleFilter, taskView]);

  useEffect(() => {
    const offline = () => {
      currentLoad.current?.abort();
      setLoadState('offline');
      setLoadError(t('status.offline'));
    };
    const online = () => void loadTasks();
    window.addEventListener('offline', offline);
    window.addEventListener('online', online);
    return () => {
      window.removeEventListener('offline', offline);
      window.removeEventListener('online', online);
    };
  }, [t, lifecycleFilter, taskView]);

  const handleAddTask = async (task: TaskInput, idempotencyKey?: string) => {
    try {
      const scope = activeScope.current;
      const created = await createTask(task, idempotencyKey);
      if (scope !== activeScope.current) return;
      pendingWrites.current?.add(created._id);
      setTasks((current) => [created, ...current.filter((row) => row._id !== created._id)]);
      setLastSyncedAt(new Date());
    } catch (issue) {
      throw new Error(safeMessage(issue, 'save', t));
    }
  };

  const handleUpdateTask = async (id: string, patch: Partial<TaskInput>) => {
    try {
      const revision = tasks.find((task) => task._id === id)?.revision;
      const updated = await updateTask(id, patch, revision);
      pendingWrites.current?.add(id);
      setTasks((current) => replaceTaskById(current, id, updated));
      setLastSyncedAt(new Date());
    } catch (issue) {
      throw new Error(safeMessage(issue, 'save', t));
    }
  };

  const handleDeleteTask = async (id: string) => {
    try {
      const revision = tasks.find((task) => task._id === id)?.revision;
      await deleteTask(id, revision);
      pendingWrites.current?.add(id);
      setTasks((current) => current.filter((task) => task._id !== id));
      setLastSyncedAt(new Date());
    } catch (issue) {
      throw new Error(safeMessage(issue, 'save', t));
    }
  };

  const handleLifecycleTask = async (id: string, action: TaskLifecycleAction) => {
    try {
      const revision = tasks.find((task) => task._id === id)?.revision;
      const updated = await transitionTaskLifecycle(id, action, revision);
      pendingWrites.current?.add(id);
      setTasks((current) => {
        if (lifecycleFilter !== 'all' && updated.lifecycleState !== lifecycleFilter) {
          return current.filter((task) => task._id !== id);
        }
        return replaceTaskById(current, id, updated);
      });
      setLastSyncedAt(new Date());
    } catch (issue) {
      throw new Error(safeMessage(issue, 'save', t));
    }
  };

  const handleUpdateSchedule = async (id: string, schedule: TaskSchedule | null) => {
    try {
      const revision = tasks.find((task) => task._id === id)?.revision;
      const updated = await updateTaskSchedule(id, schedule, revision);
      pendingWrites.current?.add(id);
      setTasks((current) => replaceTaskById(current, id, updated));
      setLastSyncedAt(new Date());
    } catch (issue) {
      throw new Error(safeMessage(issue, 'save', t));
    }
  };

  const handleUpdateDelegation = async (
    id: string,
    delegation: TaskDelegationAssignment | null
  ) => {
    try {
      const revision = tasks.find((task) => task._id === id)?.revision;
      const updated = await updateTaskDelegation(id, delegation, revision);
      pendingWrites.current?.add(id);
      setTasks((current) => replaceTaskById(current, id, updated));
      setLastSyncedAt(new Date());
    } catch (issue) {
      throw new Error(safeMessage(issue, 'save', t));
    }
  };

  const handleDelegationStatus = async (id: string, status: TaskDelegationStatus) => {
    try {
      const revision = tasks.find((task) => task._id === id)?.revision;
      const updated = await transitionTaskDelegation(id, status, revision);
      pendingWrites.current?.add(id);
      setTasks((current) => replaceTaskById(current, id, updated));
      setLastSyncedAt(new Date());
    } catch (issue) {
      throw new Error(safeMessage(issue, 'save', t));
    }
  };

  return (
    <main
      data-app-intro="ready"
      className="min-h-screen bg-slate-950 px-3 py-3 text-white sm:px-6 sm:py-5"
    >
      <div className="mx-auto max-w-7xl">
        <header className="mb-3 border-b border-white/10 pb-3 sm:mb-4 sm:pb-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">
                {t('app.title')}
              </h1>
              <p className="mt-1 max-w-2xl text-sm text-slate-300">{t('app.instruction')}</p>
            </div>
          </div>

          <div className="mt-3 flex flex-wrap items-center gap-3 text-sm">
            {loadState === 'loading' ? (
              <p role="status" aria-live="polite" className="text-slate-300">
                {t('status.loading')}
              </p>
            ) : null}
            {loadState === 'ready' ? (
              <p
                role="status"
                aria-live="polite"
                className="flex items-center gap-2 text-emerald-200"
              >
                <span aria-hidden="true" className="size-2 rounded-full bg-emerald-300" />
                {t('status.current')}
                <span className="text-slate-400">
                  · {lastSyncedAt.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                </span>
              </p>
            ) : null}
            {loadState === 'ready' ? (
              <button
                type="button"
                onClick={() => void loadTasks()}
                className="min-h-11 rounded-lg border border-white/15 px-3 py-2 font-semibold hover:bg-white/10"
              >
                {t('status.refresh')}
              </button>
            ) : null}
            {loadState === 'offline' || loadState === 'error' ? (
              <div
                role="alert"
                className="flex flex-wrap items-center gap-3 rounded-xl border border-red-300/25 bg-red-950/40 px-3 py-2 text-red-100"
              >
                <span>{loadError}</span>
                <button
                  type="button"
                  onClick={() => void loadTasks()}
                  className="min-h-11 rounded-lg bg-white/10 px-3 py-2 font-semibold hover:bg-white/20"
                >
                  {t('status.retry')}
                </button>
              </div>
            ) : null}
          </div>
        </header>

        <nav aria-label={t('nav.sections')} className="mb-4 flex flex-wrap gap-2">
          {(['tasks', 'integrations', 'account'] as AppSection[]).map((section) => (
            <button
              key={section}
              type="button"
              aria-pressed={activeSection === section}
              onClick={() => setActiveSection(section)}
              className={`min-h-11 rounded-full px-4 py-2 text-sm font-semibold ${
                activeSection === section
                  ? 'bg-cyan-200 text-slate-950'
                  : 'border border-white/10 bg-white/5 text-white/75 hover:bg-white/10'
              }`}
            >
              {t(`nav.${section}`)}
            </button>
          ))}
        </nav>

        {activeSection === 'tasks' ? (
          <nav
            aria-label={t('taskView.label')}
            className="mb-3 flex w-fit gap-1 rounded-full border border-white/10 bg-white/5 p-1"
          >
            {(['owned', 'delegated'] as TaskView[]).map((view) => (
              <button
                key={view}
                type="button"
                aria-pressed={taskView === view}
                onClick={() => setTaskView(view)}
                className={`min-h-11 rounded-full px-4 py-2 text-sm ${
                  taskView === view ? 'bg-white text-slate-950' : 'text-white/70 hover:text-white'
                }`}
              >
                {t(`taskView.${view}`)}
              </button>
            ))}
          </nav>
        ) : null}

        {activeSection === 'tasks' ? (
          <Matrix
            tasks={tasks}
            loading={loadState === 'loading'}
            onAddTask={handleAddTask}
            onUpdateTask={handleUpdateTask}
            onDeleteTask={handleDeleteTask}
            lifecycleFilter={lifecycleFilter}
            onLifecycleFilterChange={setLifecycleFilter}
            onLifecycleTask={handleLifecycleTask}
            onUpdateSchedule={handleUpdateSchedule}
            taskView={taskView}
            onUpdateDelegation={handleUpdateDelegation}
            onDelegationStatus={handleDelegationStatus}
          />
        ) : null}
        {activeSection === 'integrations' ? (
          <div className="mt-4">
            <CalendarSyncPanel
              activeTasks={taskView === 'owned' && lifecycleFilter === 'active' ? tasks : undefined}
            />
          </div>
        ) : null}
        {activeSection === 'account' ? (
          <AccountSecurityPanel issuer={runtimeConfig.oidcIssuer} onLogout={() => clearTokens()} />
        ) : null}
      </div>
    </main>
  );
}

function AppRouter() {
  const apiToken = useSyncExternalStore(subscribeToApiToken, getApiToken, getApiToken);
  const [authState, setAuthState] = useState<'checking' | 'redirecting' | 'ready' | 'oidc-error'>(
    'checking'
  );
  const callbackStarted = useRef(false);
  const authorizationStarted = useRef(false);
  const oidc = oidcConfig();

  const startOidc = (config: OidcRuntimeConfig, reset: boolean) => {
    if (authorizationStarted.current) return;
    authorizationStarted.current = true;
    if (reset) resetOidcLoginAttempt();
    setAuthState('redirecting');
    void beginOidcLogin(config)
      .then((result) => {
        if (result === 'already-started') setAuthState('oidc-error');
      })
      .catch(() => setAuthState('oidc-error'));
  };

  useEffect(() => {
    if (apiToken || !oidc) {
      setAuthState('ready');
      return;
    }
    const callback = new URL(window.location.href);
    if (callback.searchParams.has('error')) {
      setAuthState('oidc-error');
      return;
    }
    if (callback.searchParams.has('code')) {
      if (callbackStarted.current) return;
      callbackStarted.current = true;
      void completeOidcLogin(callback, oidc)
        .then((completed) => setAuthState(completed ? 'ready' : 'oidc-error'))
        .catch(() => setAuthState('oidc-error'));
      return;
    }
    startOidc(oidc, false);
  }, [apiToken]);

  if (apiToken) return <AppContent />;
  if (!oidc && authState === 'ready') return <CredentialGate mode="manual" />;
  if (oidc && authState === 'oidc-error') {
    return (
      <CredentialGate
        mode="oidc-retry"
        onOidcRetry={() => {
          authorizationStarted.current = false;
          startOidc(oidc, true);
        }}
      />
    );
  }
  return <main aria-busy="true" />;
}

export default function App() {
  return (
    <LanguageProvider>
      <AppRouter />
    </LanguageProvider>
  );
}
