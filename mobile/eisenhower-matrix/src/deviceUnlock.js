import { authenticateAsync } from 'expo-local-authentication';

export async function unlockDevice(language) {
  const polish = language === 'pl';
  try {
    const result = await authenticateAsync({
      promptMessage: polish ? 'Odblokuj Eisenhower Matrix' : 'Unlock Eisenhower Matrix',
      cancelLabel: polish ? 'Anuluj' : 'Cancel',
      disableDeviceFallback: false,
    });
    if (result.success === true) return true;
    if (['not_enrolled', 'passcode_not_set'].includes(result.error)) return 'unavailable';
  } catch {
    // A lost activity is not proof that the device lacks a lock.
  }
  return false;
}
