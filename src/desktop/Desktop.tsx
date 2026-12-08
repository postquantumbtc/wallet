import { createRoot } from 'react-dom/client';
import { useEffect, useRef, useState } from 'react';
import { ArrowDownLeft, ArrowUpRight, Plus, RotateCcw, Wallet as WalletIcon } from 'lucide-react';
import { CopyButton } from '../WalletControls';
import { call, networks, qbit, type Network, type Review, type Snapshot } from './bridge';
import { Setup, type SetupMode } from './Setup';
import '../index.css';
import './desktop.css';

type Page = 'overview' | 'receive' | 'send' | 'review' | 'settings' | SetupMode;
function Desktop() {
  const [state, setState] = useState<Snapshot | null>(null), [page, setPage] = useState<Page>('overview');
  const [busy, setBusy] = useState(false), [error, setError] = useState(''), [note, setNote] = useState('');
  const [address, setAddress] = useState(''), [value, setValue] = useState(''), [saved, setSaved] = useState(false);
  const [review, setReview] = useState<Review | null>(null), [password, setPassword] = useState('');
  const [name, setName] = useState(''), [qr, setQR] = useState('');
  const [sent, setSent] = useState('');
  const historyOffset = useRef(0);
  const working = useRef(false), reading = useRef(false), epoch = useRef(0);
  const focus = useRef<HTMLElement>(null);
  const selected = state?.profiles.find(p => p.id === state.selected);
  const ctx = { network: state?.network, wallet: state?.selected };
  async function refresh() {
    const revision = epoch.current;
    const next = await call<Snapshot>('state', { skip: historyOffset.current });
    if (revision === epoch.current) setState(next);
  }
  useEffect(() => {
    let alive = true;
    async function poll() {
      if (!alive || working.current || reading.current) return;
      reading.current = true;
      try { await refresh(); }
      catch (e) { if (alive) setError(String(e)); }
      finally { reading.current = false; }
    }
    void poll(); const timer = setInterval(() => void poll(), 3000);
    return () => { alive = false; clearInterval(timer); };
  }, []);
  useEffect(() => { focus.current?.focus(); }, [page]);
  useEffect(() => {
    let alive = true;
    setQR('');
    if (page === 'receive' && state?.address) {
      call<string>('qr', { address: state.address }).then(result => { if (alive) setQR(result); }).catch(e => setError(String(e)));
    }
    return () => { alive = false; };
  }, [page, state?.address]);
  function go(next: Page) {
    if (page === 'review' && next !== 'review') void call('cancel', ctx).catch(() => {});
    setPassword(''); setReview(null); setError(''); setNote(''); setSent(''); setPage(next);
    if (next === 'overview') historyOffset.current = 0;
    if (next === 'settings') setName(selected?.name ?? '');
    if (next === 'send') { setSaved(false); setAddress(''); setValue(''); }
  }
  async function act(fn: () => Promise<void>) {
    if (working.current) return;
    working.current = true; epoch.current++; setBusy(true); setError(''); setNote('');
    try { await fn(); await refresh(); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { working.current = false; setBusy(false); }
  }
  const setup = page === 'create' || page === 'restore';
  const sendAvailable = state?.status === 'Ready' && selected?.kind !== 'watch' && !state.pendingBroadcast && !!state.balance;
  const canSend = sendAvailable && !!state.balance?.spendable;
  const explorer = (txid: string) => void act(async () => { await call('explorer', { network: state!.network, txid }); });
  return <>
    <header className="desktop-bar"><img src="/brand/qbit-logo.svg" alt="Qbitcoin" /><span className="product">Wallet</span>
      <div className="connection" role="status"><i data-status={state?.status} />{state?.status ?? 'Connecting'}
        {state?.height != null && <small>Block {state.height.toLocaleString('en-US')}</small>}</div>
      <label className="sr-only" htmlFor="network">Network</label><select id="network" value={state?.network ?? 'main'} disabled={busy || setup || !state}
        onChange={e => void act(async () => { await call('network', { ...ctx, target: e.target.value }); go('overview'); })}>
        {(Object.keys(networks) as Network[]).map(n => <option key={n} value={n}>{networks[n]}</option>)}</select>
    </header>
    <main className="desktop-main" ref={focus} tabIndex={-1}>
      {setup && state ? <Setup key={page + state.network} mode={page} network={state.network}
        cancel={() => go('overview')} finish={() => { go('overview'); void act(async () => {}); }} /> :
      !state || !selected ? <section className="hero wallet-start welcome"><WalletIcon size={34} aria-hidden="true"/>
        <h1>Your Qbitcoin wallets</h1><p>Create a wallet on this Mac or open an existing backup.</p>
        <div className="actions"><button className="solid" disabled={!state || busy} onClick={() => go('create')}><Plus size={17}/> Create wallet</button>
          <button className="secondary" disabled={!state || busy} onClick={() => go('restore')}>Restore wallet</button></div>
      </section> : <>
        <div className="wallet-toolbar"><label htmlFor="profile">Wallet</label><select id="profile" value={selected.id} disabled={busy}
          onChange={e => void act(async () => { await call('select', { ...ctx, id: e.target.value }); go('overview'); })}>
          {state.profiles.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
          <div className="actions">
            <button className="text-button" disabled={busy} onClick={() => go('create')}><Plus size={16} aria-hidden="true"/> Create wallet</button>
            <button className="text-button" disabled={busy} onClick={() => go('restore')}><RotateCcw size={16} aria-hidden="true"/> Restore wallet</button>
            <button className="text-button" disabled={busy} onClick={() => go('settings')}>Manage</button>
          </div>
        </div>
        {page === 'overview' ? <>
          <section className="hero balance-card"><span>{selected.kind === 'watch' ? 'Watch only · Spendable balance' : 'Spendable balance'}</span>
            <h1>{state.balance ? qbit(state.balance.spendable) : '—'} <small>QBIT</small></h1>
            {state.balance && <div className="balances-extra"><span>Pending <b>{qbit(state.balance.pending)} QBIT</b></span>
              <span>Maturing rewards <b>{qbit(state.balance.immature)} QBIT</b></span></div>}
            <div className="actions"><button className="solid" disabled={busy || !sendAvailable} onClick={() => go('send')}><ArrowUpRight size={18}/> Send</button>
              <button className="secondary" disabled={busy || !state.address} onClick={() => go('receive')}><ArrowDownLeft size={18}/> Receive</button></div>
          </section>
          {selected.kind === 'watch' && state.balance && !state.address &&
            <p className="notice">This watch-only backup has no available receiving address.</p>}
          {state.pendingBroadcast && <p role="status" className="notice">Waiting for Core to acknowledge the signed payment.</p>}
          {sent && !state.pendingBroadcast && <p className="notice" role="status">Payment submitted. <button className="text-button" onClick={() => explorer(sent)}>View in Explorer</button></p>}
          <section className="panel history"><h2>Transactions</h2>
            {!state.history.length ? <p className="note">{state.status === 'Ready' ? 'No transactions yet.' : 'Checking local wallet history…'}</p> :
              state.history.map((t, i) => <article key={t.txid + i}><div><b>{({send:'Sent',receive:'Received',generate:'Mining reward',immature:'Maturing reward',orphan:'Orphaned reward'} as Record<string,string>)[t.category] ?? t.category}</b>
                <small>{new Date(t.time * 1000).toLocaleDateString('en-US')} · {t.abandoned ? 'Abandoned' : t.confirmations < 0 ? 'Conflicted' : t.confirmations === 0 ? 'Pending' : t.confirmations + ' confirmations'}</small></div>
                <div><b>{qbit(t.amount)} QBIT</b><button className="text-button" onClick={() => explorer(t.txid)}>View in Explorer ↗</button></div></article>)}
            <div className="actions">{historyOffset.current > 0 && <button className="secondary" disabled={busy} onClick={() => void act(async () => {
              historyOffset.current = Math.max(0, historyOffset.current - 20); })}>Newer transactions</button>}
              {state.hasOlderHistory && <button className="secondary" disabled={busy} onClick={() => void act(async () => {
                historyOffset.current += 20; })}>Older transactions</button>}</div>
          </section>
        </> : <section className="panel wallet-content sheet"><button className="text-button" disabled={busy} onClick={() => go('overview')}>← Overview</button>
          <h1>{page === 'receive' ? 'Receive QBIT' : page === 'send' ? 'Send QBIT' : page === 'review' ? 'Review payment' : 'Manage wallet'}</h1>
          {page === 'receive' && <><p>{networks[state.network]} · {selected.name}</p>
            {qr && <img className="qr" src={qr} alt={'QR code for ' + state.address} />}
            <h2>Receiving address</h2><p className="address">{state.address}</p>{state.address &&
              <CopyButton value={state.address} label="Copy address" write={async address => {
                if (!await call<boolean>('copy', { address })) throw new Error('Clipboard unavailable.');
              }} />}</>}
          {page === 'send' && <form onSubmit={e => { e.preventDefault(); void act(async () => {
            const quote = await call<Review>('prepare', { ...ctx, address, amount: value, saved }); setReview(quote); setPage('review');
          }); }}><p>Available · {qbit(state.balance?.spendable ?? 0)} QBIT</p>
            {state.swap && <label className="check"><input type="checkbox" checked={saved} onChange={e => setSaved(e.target.checked)}/> Use saved swap address</label>}
            <label>Recipient address<input required spellCheck={false} autoCapitalize="off" value={saved ? state.swap : address}
              readOnly={saved} onChange={e => setAddress(e.target.value)}/></label>
            {saved ? <button type="button" className="text-button" disabled={busy} onClick={() => void act(async () => {
              await call('swap', { ...ctx, address: '' }); setAddress(state.swap); setSaved(false); setNote('Swap address removed.');
            })}>Remove saved swap address</button> : address.trim() && address.trim() !== state.swap &&
              <button type="button" className="text-button" disabled={busy} onClick={() => void act(async () => {
                await call('swap', { ...ctx, address }); setSaved(true); setNote('Swap address saved.');
              })}>Save as swap address</button>}
            <label>Amount (QBIT)<input required inputMode="decimal" value={value} onChange={e => setValue(e.target.value)}/></label>
            <button className="solid" disabled={busy || !canSend}>Review payment</button></form>}
          {page === 'review' && review && <form onSubmit={e => { e.preventDefault(); void act(async () => {
            try {
              const result = await call<{ txid: string; pending: boolean }>('confirm', { ...ctx, draft: review.id, password });
              setReview(null); setPage('overview'); setSent(result.txid);
              if (result.pending) setState(previous => previous && { ...previous, pendingBroadcast: true });
            } catch (err) {
              if (/review (the payment|it) again/i.test(String(err))) { setReview(null); setPage('send'); }
              throw err;
            } finally { setPassword(''); }
          }); }}>
            <dl className="quote"><dt>Network</dt><dd>{networks[review.network]}</dd><dt>Recipient address</dt><dd className="mono">{review.address}</dd>
              <dt>Amount</dt><dd>{qbit(review.amount)} QBIT</dd><dt>Network fee</dt><dd>{qbit(review.fee)} QBIT</dd>
              <dt>Remaining balance</dt><dd>{qbit(review.remaining)} QBIT</dd></dl>
            <label>Wallet password<input type="password" required autoComplete="off" value={password} onChange={e => setPassword(e.target.value)}/></label>
            <div className="actions"><button className="solid" disabled={busy || !canSend}>Confirm and send</button>
              <button type="button" className="secondary" disabled={busy} onClick={() => go('send')}>Cancel</button></div></form>}
          {page === 'settings' && <>
            <form onSubmit={e => { e.preventDefault(); void act(async () => { await call('rename', { ...ctx, name }); setNote('Wallet renamed.'); }); }}>
              <label>Wallet name<input required maxLength={80} value={name} onChange={e => setName(e.target.value)} /></label><button className="secondary" disabled={busy}>Rename wallet</button></form>
            <button className="secondary" disabled={busy} onClick={() => void act(async () => {
              if (await call('backup', { ...ctx, kind: selected.kind })) setNote('Backup saved.'); })}>Back up wallet…</button>
          </>}
        </section>}
      </>}
      {(error || state?.problem) && <p className="notice error" role="alert">{error || state?.problem}</p>}
      {note && <p className="notice" role="status">{note}</p>}
    </main></>;
}
createRoot(document.getElementById('root')!).render(<Desktop />);
