import { useState } from 'react';
import { bytesToHex } from '@noble/hashes/utils.js';
import { RecoveryCheck } from '../WalletControls';
import { createQbitcoinWallet, recoveryWords, walletFromRecoveryWords } from '../crypto/qbitcoin';
import { makeRecoveryCheck, type WordQuestion } from '../crypto/recovery-check';
import { call, networks, type Network } from './bridge';

export type SetupMode = 'create' | 'restore';
const backupTypes = { words: 'Recovery words', file: 'Wallet backup file', key: 'Private key' } as const;
type BackupType = keyof typeof backupTypes;

export function Setup({ mode, network, finish, cancel }: { mode: SetupMode; network: Network; finish: () => void; cancel: () => void }) {
  const [method, setMethod] = useState<BackupType>('words');
  const [keySource, setKeySource] = useState<'text' | 'file'>('text');
  const [privateKey, setPrivateKey] = useState('');
  const [stage, setStage] = useState<'details' | 'save' | 'verify'>('details');
  const [backup, setBackup] = useState<{ words: string[]; questions: WordQuestion[] } | null>(null);
  const [name, setName] = useState(''), [password, setPassword] = useState(''), [repeat, setRepeat] = useState('');
  const [filePassword, setFilePassword] = useState(''), [words, setWords] = useState('');
  const [error, setError] = useState(''), [busy, setBusy] = useState(false);
  const fileBackup = mode === 'restore' && method === 'file';
  const keyBackup = mode === 'restore' && method === 'key';
  const chooseKeyFile = keyBackup && keySource === 'file';
  const title = mode === 'create' ? 'Create wallet' : 'Restore wallet';

  function changeMethod(next: BackupType) {
    setMethod(next); setError(''); setWords(''); setPrivateKey(''); setFilePassword('');
    setPassword(''); setRepeat('');
  }

  async function submit(verified = false) {
    if (busy) return;
    setBusy(true); setError('');
    try {
      if (!name.trim()) throw new Error('Enter a wallet name.');
      if (!fileBackup && (!password || password !== repeat)) throw new Error('Enter and confirm the same wallet password.');
      if (mode === 'create' && !verified) {
        const wallet = createQbitcoinWallet();
        try {
          const phrase = recoveryWords(wallet.seed).split(' ');
          setBackup({ words: phrase, questions: makeRecoveryCheck(phrase) });
          setStage('save');
        } finally { wallet.seed.fill(0); wallet.secretKey.fill(0); }
        return;
      }
      const params = { name, password, network };
      if (keyBackup) {
        const input = keySource === 'text' ? { keyText: privateKey } : {};
        if (!await call<boolean>('privateKey', { ...params, filePassword, ...input })) return;
      } else if (fileBackup) {
        if (!await call<boolean>('restore', params)) return;
      } else {
        let wallet;
        try { wallet = walletFromRecoveryWords(mode === 'create' ? backup!.words.join(' ') : words); }
        catch { throw new Error('Enter all 24 English recovery words in order. Check their spelling.'); }
        try { await call('fixed', { ...params, seed: bytesToHex(wallet.seed) }); }
        finally { wallet.seed.fill(0); wallet.secretKey.fill(0); }
      }
      setPassword(''); setRepeat(''); setFilePassword(''); setPrivateKey(''); setWords(''); setBackup(null); finish();
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }

  return <section className="panel wallet-content sheet">
    <div className="sheet-top"><span>{networks[network]}</span><button className="text-button" disabled={busy} onClick={cancel}>Cancel</button></div>
    <h1>{stage === 'save' ? 'Save your recovery words' : stage === 'verify' ? 'Verify your recovery words' : title}</h1>
    {stage === 'details' ? <form onSubmit={e => { e.preventDefault(); void submit(); }}>
      {mode === 'restore' && <fieldset className="wallet-networks" disabled={busy}><legend>Backup type</legend>
        {(Object.keys(backupTypes) as BackupType[]).map(m => <label key={m}><input type="radio" name="backup-type" value={m}
          checked={method === m} onChange={() => changeMethod(m)} />{backupTypes[m]}</label>)}</fieldset>}
      <label>Wallet name<input required maxLength={80} value={name} autoFocus onChange={e => setName(e.target.value)} /></label>
      {mode === 'restore' && method === 'words' && <label>24 recovery words<textarea required rows={4} value={words} spellCheck={false}
        autoCorrect="off" autoCapitalize="off" autoComplete="off" onChange={e => setWords(e.target.value)} /></label>}
      {keyBackup && <>
        <fieldset className="wallet-networks" disabled={busy}><legend>Private key source</legend>
          {(['text', 'file'] as const).map(source => <label key={source}><input type="radio" name="key-source" value={source}
            checked={keySource === source} onChange={() => { setKeySource(source); setPrivateKey(''); setFilePassword(''); setError(''); }} />
            {source === 'text' ? 'Enter key' : 'Key file'}</label>)}</fieldset>
        {keySource === 'text' ? <><label>Private key<textarea className="private-key" required rows={3} maxLength={32768}
          value={privateKey} aria-describedby="key-format" spellCheck={false} autoCorrect="off" autoCapitalize="off"
          autoComplete="off" onChange={e => setPrivateKey(e.target.value)} /></label>
          <p className="note" id="key-format">Paste your Qbitcoin ML-DSA-87 private key in hexadecimal or PKCS#8 PEM format.</p></> :
          <p className="note">Choose a raw, hexadecimal, or PKCS#8 (PEM or DER) Qbitcoin private key file.</p>}
      </>}
      {keyBackup && <label>Private key password (if encrypted)
        <input type="password" autoComplete="off" value={filePassword}
        onChange={e => setFilePassword(e.target.value)} /></label>}
      <label>Wallet password<input required={!fileBackup} type="password" autoComplete="off" value={password}
        onChange={e => setPassword(e.target.value)} /></label>
      {fileBackup ? <p className="note">Choose a Core backup or a Qbitcoin Wallet backup. Enter its password, or choose one for an unencrypted wallet. Leave it empty for a watch-only backup.</p>
        : <label>Confirm wallet password<input type="password" autoComplete="off" required value={repeat} onChange={e => setRepeat(e.target.value)} /></label>}
      <button className="solid" disabled={busy}>{busy ? 'Opening wallet…' : fileBackup ? 'Choose wallet backup…' : chooseKeyFile ? 'Choose key file…' :
        mode === 'create' ? 'Create recovery words' : 'Restore wallet'}</button>
    </form> : stage === 'save' ? <>
      <p className="intro">Keep these 24 words in order somewhere private. Anyone with them can use your QBIT.</p>
      <ol aria-label="Recovery words" className="words">{backup!.words.map((w, i) => <li key={i}><span>{i + 1}</span>{w}</li>)}</ol>
      <button className="solid" onClick={() => setStage('verify')}>I’ve saved my words</button>
    </> : <><p className="intro">Use your saved copy to select the word at each position.</p>
      <RecoveryCheck backup={backup!} busy={busy} onBack={() => setStage('save')} onVerified={() => void submit(true)} /></>}
    {error && <p className="error" role="alert">{error}</p>}
  </section>;
}
