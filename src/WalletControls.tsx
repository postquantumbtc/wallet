import { useState } from 'react';
import { ArrowRight, Check, Copy } from 'lucide-react';
import { answersMatch, type WordQuestion } from './crypto/recovery-check';

export function CopyButton({ value, label, write = text => navigator.clipboard.writeText(text) }: {
  value: string; label: string; write?: (text: string) => Promise<void>;
}) {
  const [result, setResult] = useState<'idle' | 'done' | 'blocked'>('idle');
  async function copy() {
    try {
      await write(value);
      setResult('done');
    } catch {
      setResult('blocked');
    }
  }
  return <>
    <button className="secondary" onClick={copy}>
      {result === 'done' ? <Check size={16} /> : <Copy size={16} />}
      {result === 'done' ? 'Copied' : label}
    </button>
    <span role="status" className={result === 'blocked' ? 'note' : 'sr-only'}>
      {result === 'blocked' ? 'Copy is unavailable here. Select the text and copy it manually.' : result === 'done' ? 'Copied to clipboard.' : ''}
    </span>
  </>;
}

export function RecoveryCheck({ backup, busy, onBack, onVerified }: {
  backup: { words: string[]; questions: WordQuestion[] }; busy: boolean; onBack: () => void; onVerified: () => void;
}) {
  const [answers, setAnswers] = useState(() => backup.questions.map(() => ''));
  const [incorrect, setIncorrect] = useState(false);
  return <form className="recovery-check" onSubmit={event => {
    event.preventDefault();
    if (busy || answers.some(answer => !answer)) return;
    if (answersMatch(backup.words, backup.questions, answers)) onVerified();
    else setIncorrect(true);
  }}>
    {backup.questions.map(({ position, options }, i) => <fieldset key={position} disabled={busy}>
      <legend>Word {position}</legend>
      <div className="word-options">{options.map(word => <label key={word}>
        <input type="radio" name={`word-${position}`} checked={answers[i] === word}
          onChange={() => {
            setAnswers(previous => previous.map((answer, j) => j === i ? word : answer));
            setIncorrect(false);
          }} />
        <span>{word}</span>
      </label>)}</div>
    </fieldset>)}
    {incorrect && <p className="error" role="alert">Those words don’t match. Check the numbers in your saved copy and try again.</p>}
    <div className="check-actions">
      <button type="button" className="secondary" onClick={onBack} disabled={busy}>Back to words</button>
      <button type="submit" className="solid" disabled={busy || answers.some(answer => !answer)}>
        {busy ? 'Preparing your address…' : 'Verify words'} {!busy && <ArrowRight size={18} />}
      </button>
    </div>
  </form>;
}
