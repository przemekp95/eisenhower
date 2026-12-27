// Access tokens rotate within one account. Invalidate work only when leaving that account.
let generation = 0;

export function invalidateUserScope() {
  generation += 1;
}

export function captureUserScope() {
  const started = generation;
  return () => started === generation;
}
