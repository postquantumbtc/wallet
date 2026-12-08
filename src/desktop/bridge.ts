import type { QbitcoinNetwork } from '../crypto/qbitcoin';

export const networks = { main: 'Mainnet', aden: 'Aden testnet' };
export type Network = QbitcoinNetwork;
export type Profile = { id: string; name: string; kind: 'words' | 'key' | 'reserve' | 'core' | 'watch' };
export type Transaction = { txid: string; category: string; amount: number; confirmations: number; time: number; abandoned: boolean };
export type Snapshot = {
  network: Network; profiles: Profile[]; selected: string; swap: string; status: 'Connecting' | 'Syncing' | 'Ready';
  height: number | null; address: string | null; balance: { spendable: number; pending: number; immature: number } | null;
  history: Transaction[]; hasOlderHistory: boolean; pendingBroadcast: boolean; problem?: string;
};
export type Review = { id: string; network: Network; wallet: string; address: string; amount: number; fee: number; remaining: number };

declare global {
  interface Window {
    webkit: { messageHandlers: { wallet: { postMessage: (value: unknown) => Promise<unknown> } } };
  }
}
export function call<T>(action: string, params: Record<string, unknown> = {}): Promise<T> {
  return window.webkit.messageHandlers.wallet.postMessage({ action, params }) as Promise<T>;
}
export function qbit(sat: number) {
  const n = BigInt(sat), abs = n < 0n ? -n : n;
  const frac = (abs % 100000000n).toString().padStart(8, '0').replace(/0+$/, '');
  return (n < 0n ? '−' : '') + (abs / 100000000n).toLocaleString('en-US') + (frac ? '.' + frac : '');
}
