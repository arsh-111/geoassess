/** Unsaved-changes guard for the Settings form (BrowserRouter has no useBlocker). */
let dirty = false;

export function setFormDirty(value: boolean) {
  dirty = value;
}

export function isFormDirty() {
  return dirty;
}

/** Returns true when it is fine to navigate away (no edits, or user confirmed discard). */
export function confirmDiscard(): boolean {
  if (!dirty) return true;
  const ok = window.confirm('You have unsaved instrument settings. Discard them?');
  if (ok) dirty = false;
  return ok;
}

if (typeof window !== 'undefined') {
  window.addEventListener('beforeunload', (e) => {
    if (dirty) e.preventDefault();
  });
}
