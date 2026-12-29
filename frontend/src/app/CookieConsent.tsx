import { useEffect, useRef } from 'react';
import { useConsent } from './consent';

/** Asked once on any page, before anything optional is stored. Not modal: the app stays usable. */
export function CookieConsent() {
  const { choice, reopened, choose } = useConsent();
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    if (choice === null && reopened) ref.current?.focus();
  }, [choice, reopened]);
  if (choice !== null) return null;
  return (
    <section ref={ref} className="consent" aria-labelledby="consent-title" tabIndex={-1}>
      <h2 id="consent-title">Cookies and saved settings</h2>
      <p>
        SensorSense uses no tracking or advertising cookies. If you accept, this browser remembers
        your theme, your name and your view settings.
      </p>
      <details>
        <summary>What is stored</summary>
        <p>
          <strong>Always, because the app needs it:</strong> your sign-in for this tab, field
          readings waiting to be sent, an offline copy of the app itself, and this choice.
        </p>
        <p>
          <strong>Only if you accept:</strong> colour theme, the name you sign acknowledgements
          with, and each asset’s view and replay settings. Rejecting deletes any already saved.
        </p>
      </details>
      <div className="consent-actions">
        <button type="button" className="btn" onClick={() => choose('rejected')}>
          Reject
        </button>
        <button type="button" className="btn" onClick={() => choose('accepted')}>
          Accept
        </button>
      </div>
    </section>
  );
}
