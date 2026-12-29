import { useEffect, useState, type FormEvent } from 'react';
import { useAskStream, type AskEvent } from '../../api/hooks/analytics';
import { ErrorBox, Pending } from '../../components/Feedback';
import { useWorkspace } from '../workspace/workspaceStore';

interface Step {
  tool: string;
  args: Record<string, unknown>;
  state: 'running' | 'done' | 'failed';
}

/** The arguments worth showing (the asset is implied by the page). */
function argText(args: Record<string, unknown>) {
  return Object.entries(args)
    .filter(([k, v]) => k !== 'asset_id' && v !== null && v !== undefined && v !== '')
    .map(([k, v]) => `${k}=${typeof v === 'string' ? v : JSON.stringify(v)}`)
    .join(', ');
}

/**
 * Free-text question about the asset (POST /assets/{id}/ask/stream). Tool calls are listed
 * live; while a tool works on one instrument, the 3D view flies to it and highlights it.
 */
export function AssistantBox({ assetId }: { assetId: string }) {
  const [question, setQuestion] = useState('');
  const [steps, setSteps] = useState<Step[]>([]);

  const onEvent = (e: AskEvent) => {
    if (e.type === 'tool_start') {
      setSteps((s) => [...s, { tool: e.tool, args: e.args, state: 'running' }]);
      const code = typeof e.args.sensor_id === 'string' ? e.args.sensor_id.toUpperCase() : null;
      const ws = useWorkspace.getState();
      if (code && code !== ws.aiFocus) {
        ws.setAiFocus(code);
        ws.flyTo(code);
      }
    } else if (e.type === 'tool_end') {
      // Tools run one at a time, so a tool_end closes the last step.
      setSteps((s) =>
        s.map((x, j) => (j === s.length - 1 ? { ...x, state: e.ok ? 'done' : 'failed' } : x)),
      );
    }
  };
  const ask = useAskStream(assetId, onEvent);
  const valid = question.trim().length >= 3 && question.length <= 500;

  // The highlight only lasts while the assistant works (and never outlives this panel).
  useEffect(() => {
    if (!ask.isPending) useWorkspace.getState().setAiFocus(null);
  }, [ask.isPending]);
  useEffect(() => () => useWorkspace.getState().setAiFocus(null), []);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!valid || ask.isPending) return;
    setSteps([]);
    ask.mutate(question.trim());
  };

  return (
    <details className="assistant">
      <summary>Ask about this asset</summary>
      <form onSubmit={submit} className="assistant-form">
        <label htmlFor="ask-q" className="visually-hidden">
          Question
        </label>
        <textarea
          id="ask-q"
          className="input"
          rows={2}
          maxLength={500}
          placeholder="e.g. Which instruments are alerting and why?"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) submit(e);
          }}
        />
        <button type="submit" className="btn btn-primary" disabled={!valid || ask.isPending}>
          {ask.isPending ? 'Thinking…' : 'Ask'}
        </button>
      </form>
      {steps.length > 0 && (
        <ol className="assistant-steps" aria-label="Tool calls" aria-live="polite">
          {steps.map((s, i) => (
            <li key={i} className={`step-${s.state}`}>
              <span aria-hidden="true">
                {s.state === 'running' ? '⟳' : s.state === 'done' ? '✓' : '✕'}
              </span>{' '}
              <code>{s.tool}</code>
              {argText(s.args) && <span className="muted"> ({argText(s.args)})</span>}
              <span className="visually-hidden">
                {s.state === 'running' ? ' running' : s.state === 'done' ? ' done' : ' failed'}
              </span>
            </li>
          ))}
        </ol>
      )}
      {ask.isPending && steps.length === 0 && <Pending>Analysing the asset…</Pending>}
      {ask.isError && <ErrorBox error={ask.error} onRetry={() => ask.mutate(question.trim())} />}
      {ask.data && !ask.isPending && (
        <div className="assistant-answer" aria-live="polite">
          <p className="assistant-text">{ask.data.answer}</p>
          <p className="muted">
            {ask.data.mode === 'llm'
              ? `Answered by ${String(ask.data.model ?? 'the language model')}`
              : 'Offline mode (no API key)'}
            {ask.data.note ? ` · ${String(ask.data.note)}` : ''}
          </p>
        </div>
      )}
    </details>
  );
}
