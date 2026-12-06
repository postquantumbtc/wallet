import { useEffect, useRef, useState } from 'react';
import { ArrowRight, Check, Copy, RefreshCw } from 'lucide-react';
import { bytesToHex } from '@noble/hashes/utils.js';
import { sha256 } from '@noble/hashes/sha2.js';
import { createQbitcoinWallet, qbitcoinAddress, recoveryWords, type QbitcoinNetwork } from './crypto/qbitcoin';
import { answersMatch, makeRecoveryCheck, type WordQuestion } from './crypto/recovery-check';

type Backup = { words: string[]; questions: WordQuestion[]; addresses: Record<QbitcoinNetwork, string>; commitment: string };
type Balance = { confirmed_sat: number; pending_sat: number; immature_sat: number };

function CopyButton({ value, label }: { value: string; label: string }) {
  const [result, setResult] = useState<'idle' | 'done' | 'blocked'>('idle');
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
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

function amount(satoshis: number) {
  return (satoshis / 100_000_000).toLocaleString('en-US', { maximumFractionDigits: 8 });
}

function RecoveryCheck({ backup, busy, onBack, onVerified }: {
  backup: Backup; busy: boolean; onBack: () => void; onVerified: () => void;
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

export default function App() {
  const [network, setNetwork] = useState<QbitcoinNetwork>(() =>
    new URLSearchParams(window.location.search).get('network') === 'chernobyl' ? 'chernobyl' : 'main');
  const [backup, setBackup] = useState<Backup | null>(null);
  const [balance, setBalance] = useState<Balance | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [showWords, setShowWords] = useState(false);
  const [checking, setChecking] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const step = !backup ? 'create' : balance ? 'ready' : checking ? 'verify' : 'save';
  useEffect(() => { if (step !== 'create') heading.current?.focus(); }, [step]);
  const [registered, setRegistered] = useState<Partial<Record<QbitcoinNetwork, boolean>>>({});
  const networkLabel = network === 'main' ? 'Mainnet' : 'Chernobyl testnet';

  function create() {
    setError('');
    try {
      const wallet = createQbitcoinWallet();
      try {
        const words = recoveryWords(wallet.seed).split(' ');
        setBackup({ words, questions: makeRecoveryCheck(words),
          addresses: { main: qbitcoinAddress(wallet.publicKey, 'main'), chernobyl: qbitcoinAddress(wallet.publicKey, 'chernobyl') },
          commitment: bytesToHex(sha256(wallet.publicKey)) });
      } finally {
        wallet.seed.fill(0);
        wallet.secretKey.fill(0);
      }
    } catch {
      setError('Could not create a wallet on this device. Try a current browser using HTTPS.');
    }
  }

  async function connect(target: QbitcoinNetwork) {
    if (!backup || busy) return;
    setBusy(true);
    setError('');
    try {
      const endpoint = `/api/v1/${target}/wallets`;
      const response = registered[target]
        ? await fetch(`${endpoint}/${backup.commitment}`, { cache: 'no-store' })
        : await fetch(endpoint, { method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ commitment: backup.commitment }) });
      if (!response.ok) {
        throw new Error(response.status === 429 ? 'Too many wallets created. Keep your words and try again later.' :
          'Could not reach the wallet service. Keep your words and try again.');
      }
      const result = await response.json();
      if (result.address !== backup.addresses[target] || result.network !== target || result.watch_only !== true ||
          ![result.confirmed_sat, result.pending_sat, result.immature_sat].every(n => Number.isSafeInteger(n) && n >= 0)) {
        throw new Error('Could not confirm your wallet details. Keep your words and try again.');
      }
      setNetwork(target);
      setRegistered(previous => ({ ...previous, [target]: true }));
      setBalance(result);
    } catch (cause) {
      setError(cause instanceof Error && cause.name === 'Error' ? cause.message : 'Connection interrupted. Please try again.');
    } finally {
      setBusy(false);
    }
  }

  const words = backup && <div className="word-group">
    <ol aria-label="Recovery words" className="words">
      {backup.words.map((word, i) => <li key={i}><span aria-hidden="true">{i + 1}</span>{word}</li>)}
    </ol>
    <CopyButton value={backup.words.join(' ')} label="Copy words" />
  </div>;

  return <div className="shell">
    <a href="#main" className="skip">Skip to content</a>
    <header className="topbar"><div className="bar-inner">
      <a className="brand" href="#main" aria-label="QBIT Wallet"><span className="mark" aria-hidden="true" />
        <b>qbit</b><span className="brand-divider" /><span>Wallet</span></a>
      <nav className="main-nav" aria-label="Qbitcoin services">
        <a href="https://explorer.postquantumbtc.org/" target="_blank" rel="noopener noreferrer">Explorer</a>
        <a href="#main" aria-current="page">Wallet</a>
        <a href="https://swap.postquantumbtc.org/" target="_blank" rel="noopener noreferrer">Swap</a>
      </nav>
    </div></header>
    <main id="main" className="wrap" tabIndex={-1}>
      <section className={backup ? 'panel wallet-content' : 'hero wallet-start'}>
      {!backup ? <>
        <h1>Create a wallet</h1>
        <p className="intro">Get an address to receive QBIT.</p>
        <button className="solid wallet-primary" onClick={create}>Create wallet <ArrowRight size={18} /></button>
      </> : step === 'save' ? <>
        <h1 ref={heading} tabIndex={-1}>Save your recovery words</h1>
        <p className="intro">Keep these 24 words in order somewhere private. Anyone with them can use your QBIT.</p>
        {words}
        <button className="solid wallet-primary" onClick={() => setChecking(true)}>I’ve saved my words <ArrowRight size={18} /></button>
      </> : !balance ? <>
        <h1 ref={heading} tabIndex={-1}>Verify your recovery words</h1>
        <p className="intro">Use your saved copy to select the word at each position.</p>
        <RecoveryCheck backup={backup} busy={busy} onVerified={() => connect(network)}
          onBack={() => { setError(''); setChecking(false); }} />
      </> : <>
        <h1 ref={heading} tabIndex={-1}>Your wallet</h1>
        <p className="intro">{networkLabel}</p>
        <div className="balance"><span>Balance</span><strong>{amount(balance.confirmed_sat)} <small>QBIT</small></strong>
          {balance.pending_sat > 0 && <span>Pending: {amount(balance.pending_sat)} QBIT</span>}
          {balance.immature_sat > 0 && <span>Mining rewards maturing: {amount(balance.immature_sat)} QBIT</span>}
          <button className="text-button" onClick={() => connect(network)} disabled={busy}><RefreshCw size={15} />{busy ? 'Refreshing…' : 'Refresh balance'}</button>
        </div>
        <h2>Receiving address</h2>
        <p className="address">{backup.addresses[network]}</p>
        <CopyButton key={network} value={backup.addresses[network]} label="Copy address" />
        <div className="backup"><button className="text-button" disabled={busy}
          onClick={() => connect(network === 'main' ? 'chernobyl' : 'main')}>
          {network === 'main' ? 'View Chernobyl testnet' : 'Back to Mainnet'}
        </button></div>
        <div><button className="text-button" aria-expanded={showWords} onClick={() => setShowWords(!showWords)}>
          {showWords ? 'Hide recovery words' : 'Show recovery words'}
        </button>{showWords && words}</div>
      </>}
      {error && <p className="error" role="alert">{error}</p>}
      </section>
    </main>
    <footer className="foot"><div className="wrap foot-in">
      <span className="foot-brand"><i className="mini-mark" aria-hidden="true" /> QBIT Wallet</span>
      <a href="https://postquantumbtc.org/" target="_blank" rel="noopener noreferrer">Qbitcoin ↗</a>
    </div></footer>
  </div>;
}
