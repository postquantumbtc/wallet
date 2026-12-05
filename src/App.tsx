import { useState } from 'react';
import { ArrowRight, Check, Copy, RefreshCw, Wallet } from 'lucide-react';
import { bytesToHex } from '@noble/hashes/utils.js';
import { sha256 } from '@noble/hashes/sha2.js';
import { createQbitcoinWallet, qbitcoinAddress, recoveryWords, type QbitcoinNetwork } from './crypto/qbitcoin';

type Backup = { words: string; addresses: Record<QbitcoinNetwork, string>; commitment: string };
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

export default function App() {
  const [network, setNetwork] = useState<QbitcoinNetwork>(() =>
    new URLSearchParams(window.location.search).get('network') === 'chernobyl' ? 'chernobyl' : 'main');
  const [backup, setBackup] = useState<Backup | null>(null);
  const [balance, setBalance] = useState<Balance | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [showWords, setShowWords] = useState(false);
  const [registered, setRegistered] = useState<Partial<Record<QbitcoinNetwork, boolean>>>({});
  const networkLabel = network === 'main' ? 'Mainnet' : 'Chernobyl testnet';

  function create() {
    setError('');
    try {
      const wallet = createQbitcoinWallet();
      setBackup({ words: recoveryWords(wallet.seed),
        addresses: { main: qbitcoinAddress(wallet.publicKey, 'main'), chernobyl: qbitcoinAddress(wallet.publicKey, 'chernobyl') },
        commitment: bytesToHex(sha256(wallet.publicKey)) });
      wallet.seed.fill(0);
      wallet.secretKey.fill(0);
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
      {backup.words.split(' ').map((word, i) => <li key={i}><span aria-hidden="true">{i + 1}</span>{word}</li>)}
    </ol>
    <CopyButton value={backup.words} label="Copy words" />
  </div>;

  return <div className="shell">
    <header><span className="brand"><Wallet size={23} strokeWidth={2.2} aria-hidden="true" />QBIT Wallet</span></header>
    <main>
      {!backup ? <>
        <h1>Create a wallet</h1>
        <p className="intro">Get an address to receive QBIT.</p>
        <button className="primary" onClick={create}>Create wallet <ArrowRight size={18} /></button>
      </> : !balance ? <>
        <h1>Save your recovery words</h1>
        <p className="intro">Keep these 24 words in order somewhere private. Anyone with them can use your QBIT.</p>
        {words}
        <button className="primary" disabled={busy} onClick={() => connect(network)}>{busy ? 'Preparing your address…' : 'I’ve saved my words'} {!busy && <ArrowRight size={18} />}</button>
      </> : <>
        <h1>Your wallet</h1>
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
    </main>
  </div>;
}
