import { useEffect, useRef, useState } from 'react';
import { AppState } from 'react-native';
import {
  clearTokens, getApiToken, hasSavedSession, restoreSession, signIn, signOut, subscribeToApiToken,
} from '../authSession';
import { unlockDevice } from '../deviceUnlock';
import { loadLanguage } from '../services/storage';

export default function useSessionLock() {
  const [token, setToken] = useState(getApiToken);
  const [locked, setLocked] = useState(false);
  const [busy, setBusy] = useState(!token);
  const [message, setMessage] = useState('');
  const [language, setLanguage] = useState('pl');
  const [resume, setResume] = useState(0);
  const lock = useRef(false);
  const inFlight = useRef(false);
  const foreground = useRef(AppState.currentState !== 'background');
  const retry = useRef(null);
  const backgroundCount = useRef(0);
  const pendingNativeResult = useRef(null);

  function changeLock(value) {
    if (!value) pendingNativeResult.current = null;
    lock.current = value;
    setLocked(value);
  }

  async function run(action) {
    if (inFlight.current) return;
    inFlight.current = true;
    retry.current = action;
    setBusy(true);
    setMessage('');
    try {
      await action();
    } catch {
      setMessage(action === signOut ? 'logoutError' : 'connectionError');
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  async function unlock() {
    const locale = await loadLanguage().catch(() => 'pl');
    setLanguage(locale);
    if (!foreground.current || !lock.current) return;
    // Android may deliver the PIN activity result just before AppState becomes active.
    // Consume it once, on immediate resume only. Never refresh or render in background.
    const pending = pendingNativeResult.current;
    pendingNativeResult.current = null;
    const age = pending ? Date.now() - pending.at : Infinity;
    const verified = age >= 0 && age < 1200 ? pending.result : await unlockDevice(locale);
    if (!lock.current) return;
    if (!foreground.current) {
      pendingNativeResult.current = { result: verified, at: Date.now() };
      return;
    }
    if (verified === 'unavailable') {
      // Preserve the account-specific cache, but require a new browser login.
      if (getApiToken()) await clearTokens(getApiToken());
      changeLock(false);
      setMessage('unavailable');
      return;
    }
    if (verified !== true) return;
    const warm = Boolean(getApiToken());
    const beforeRefresh = backgroundCount.current;
    if (!warm) await restoreSession();
    if (!foreground.current) return;
    if (getApiToken() && backgroundCount.current !== beforeRefresh) return unlock();
    setToken(getApiToken());
    changeLock(false);
    if (warm) setResume(value => value + 1);
  }

  async function start() {
    if (await hasSavedSession()) {
      changeLock(true);
      await unlock();
    }
  }

  useEffect(() => {
    foreground.current = AppState.currentState !== 'background';
    const unsubscribe = subscribeToApiToken(() => {
      const current = getApiToken();
      if (current && (lock.current || !foreground.current)) {
        changeLock(true);
        return;
      }
      setToken(current);
      if (!current) changeLock(false);
    });
    const subscription = AppState.addEventListener('change', state => {
      if (state === 'background') {
        backgroundCount.current += 1;
        pendingNativeResult.current = null;
        foreground.current = false;
        if (getApiToken()) changeLock(true);
      } else if (state === 'active') {
        foreground.current = true;
        if (lock.current) void run(unlock);
        else if (getApiToken()) setResume(value => value + 1);
      }
    });
    if (!getApiToken()) void run(start);
    return () => {
      foreground.current = false;
      unsubscribe();
      subscription?.remove();
    };
  }, []);

  return {
    token, locked, busy, language, resume, message, lock,
    login: () => run(signIn),
    logout: () => run(signOut),
    unlock: () => run(unlock),
    retry: () => run(retry.current),
  };
}
