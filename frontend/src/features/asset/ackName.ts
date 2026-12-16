/** The analyst name used for acknowledgements and verdicts, remembered in this browser. */
const NAME_KEY = 'sensorsense:ack-name';

export function readAckName() {
  try {
    return localStorage.getItem(NAME_KEY) ?? '';
  } catch {
    return '';
  }
}

export function saveAckName(v: string) {
  try {
    localStorage.setItem(NAME_KEY, v);
  } catch {
    /* private mode: ignore */
  }
}
