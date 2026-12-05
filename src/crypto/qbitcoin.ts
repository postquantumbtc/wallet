import { sha256 } from '@noble/hashes/sha2.js';
import { abytes, randomBytes } from '@noble/hashes/utils.js';
import { ml_dsa87 } from '@noble/post-quantum/ml-dsa.js';
import { entropyToMnemonic, mnemonicToEntropy } from '@scure/bip39';
import { wordlist } from '@scure/bip39/wordlists/english.js';
import { bech32m } from '@scure/base';

export const QBITCOIN_HRP = { main: 'qbc', chernobyl: 'chernobyl' } as const;
export type QbitcoinNetwork = keyof typeof QBITCOIN_HRP;

export interface QbitcoinWallet {
  seed: Uint8Array;
  publicKey: Uint8Array;
  secretKey: Uint8Array;
}

export function createQbitcoinWallet(seed: Uint8Array = randomBytes(32)): QbitcoinWallet {
  const keyPair = ml_dsa87.keygen(seed);
  return { ...keyPair, seed: Uint8Array.from(seed) };
}

export function qbitcoinAddress(publicKey: Uint8Array, network: QbitcoinNetwork): string {
  abytes(publicKey, ml_dsa87.lengths.publicKey, 'ML-DSA-87 public key');
  const program = sha256(publicKey);
  return bech32m.encode(QBITCOIN_HRP[network], [2, ...bech32m.toWords(program)]);
}

export function recoveryWords(seed: Uint8Array): string {
  abytes(seed, 32, 'QBIT wallet seed');
  return entropyToMnemonic(seed, wordlist);
}

export function walletFromRecoveryWords(words: string): QbitcoinWallet {
  const entropy = mnemonicToEntropy(words.trim().toLowerCase().split(/\s+/).join(' '), wordlist);
  abytes(entropy, 32, 'QBIT wallet seed');
  return createQbitcoinWallet(entropy);
}
