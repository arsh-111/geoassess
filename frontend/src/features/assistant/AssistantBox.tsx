import { useState, type FormEvent } from 'react';
import { useAsk } from '../../api/hooks/analytics';
import { ErrorBox, Pending } from '../../components/Feedback';

/** Free-text question about the asset (POST /assets/{id}/ask). */
export function AssistantBox({ assetId }: { assetId: string }) {
  const [question, setQuestion] = useState('');
  const ask = useAsk(assetId);
  const valid = question.trim().length >= 3 && question.length <= 500;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (valid) ask.mutate(question.trim());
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
      {ask.isPending && <Pending>Analysing the asset…</Pending>}
      {ask.isError && <ErrorBox error={ask.error} onRetry={() => ask.mutate(question.trim())} />}
      {ask.data && (
        <div className="assistant-answer" aria-live="polite">
          <p>{ask.data.answer}</p>
          <p className="muted">
            Mode: {ask.data.mode}
            {ask.data.tool_calls.length > 0 &&
              ` · tools: ${ask.data.tool_calls.map((t) => t.tool).join(', ')}`}
          </p>
        </div>
      )}
    </details>
  );
}
