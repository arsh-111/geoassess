import { create } from 'zustand';

/**
 * Consent for optional browser storage. The app sets no cookies; it uses localStorage for
 * preferences (theme, name, view settings), written only after "Accept" and deleted on
 * "Reject". Necessary storage is not gated: the sign-in token (sessionStorage), field data
 * waiting to be sent (IndexedDB), the offline app shell (service worker) and this choice.
 */
export type ConsentChoice = 'accepted' | 'rejected';

const KEY = 'sensorsense.consent';

function read(): ConsentChoice | null {
  try {
    const v = localStorage.getItem(KEY);
    return v === 'accepted' || v === 'rejected' ? v : null;
  } catch {
    return null;
  }
}

function write(choice: ConsentChoice | null) {
  try {
    if (choice) localStorage.setItem(KEY, choice);
    else localStorage.removeItem(KEY);
    if (choice === 'rejected')
      Object.keys(localStorage)
        .filter((k) => k.startsWith('sensorsense') && k !== KEY)
        .forEach((k) => localStorage.removeItem(k));
  } catch {
    /* storage unavailable: the choice holds for this page */
  }
}

interface ConsentState {
  /** null = not asked yet, or asked again from "Cookie settings". */
  choice: ConsentChoice | null;
  reopened: boolean;
  choose: (choice: ConsentChoice) => void;
  reopen: () => void;
}

export const useConsent = create<ConsentState>()((set) => ({
  choice: read(),
  reopened: false,
  choose: (choice) => {
    write(choice);
    set({ choice });
  },
  reopen: () => {
    write(null);
    set({ choice: null, reopened: true });
  },
}));

/** Remember an optional setting; does nothing unless the user accepted. */
export function savePreference(key: string, value: string) {
  if (useConsent.getState().choice !== 'accepted') return;
  try {
    localStorage.setItem(key, value);
  } catch {
    /* private mode or full storage: not remembered */
  }
}
