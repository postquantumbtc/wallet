import { sha3_512 } from '@noble/hashes/sha3.js';
import { concatBytes, hexToBytes } from '@noble/hashes/utils.js';

/**
 * Pure SHA3-512 Winternitz One-Time Signature (WOTS+-512, w=4, n=64 bytes / 512-bit).
 * Relies strictly on 512-bit SHA3-512 collision/preimage resistance with randomized
 * pubSeed-bound message hashing and constant-time chain verification.
 */
const N = 64; // 512-bit hash blocks
const W = 4; // 2 bits per digit (3 steps max per chain)
const LEN1 = 256; // 512 bits / 2 bits per digit
const LEN2 = 5; // max checksum = 256 * 3 = 768; 4^5 - 1 = 1023 >= 768
export const WOTS_LEN = LEN1 + LEN2; // 261 chains

function prfKey(skSeed: Uint8Array, chainIndex: number): Uint8Array {
  const buf = new Uint8Array(N + 2);
  buf.set(skSeed, 0);
  buf[N] = chainIndex & 0xff;
  buf[N + 1] = (chainIndex >> 8) & 0xff;
  return sha3_512(buf);
}

function chainStep(
  input: Uint8Array,
  startStep: number,
  steps: number,
  pubSeed: Uint8Array,
  chainIndex: number
): Uint8Array {
  let acc: Uint8Array = new Uint8Array(input);
  if (steps === 0) return acc;

  const buf = new Uint8Array(N + 3 + N);
  buf.set(pubSeed, 0);
  buf[N] = chainIndex & 0xff;
  buf[N + 1] = (chainIndex >> 8) & 0xff;

  for (let s = startStep; s < startStep + steps; s++) {
    buf[N + 2] = s & 0xff;
    buf.set(acc, N + 3);
    acc = sha3_512(buf);
  }
  return acc;
}

function base4DigitsWithChecksum(msgDigest: Uint8Array): number[] {
  const digits: number[] = [];
  let csum = 0;
  for (let i = 0; i < msgDigest.length; i++) {
    const b = msgDigest[i];
    const d0 = (b >> 6) & 0x03;
    const d1 = (b >> 4) & 0x03;
    const d2 = (b >> 2) & 0x03;
    const d3 = b & 0x03;
    digits.push(d0, d1, d2, d3);
    csum += (W - 1 - d0) + (W - 1 - d1) + (W - 1 - d2) + (W - 1 - d3);
  }
  digits.push(
    (csum >> 8) & 0x03,
    (csum >> 6) & 0x03,
    (csum >> 4) & 0x03,
    (csum >> 2) & 0x03,
    csum & 0x03
  );
  return digits;
}

export interface WotsKeyPair {
  publicKey: Uint8Array; // 64B pubSeed + 261 * 64B = 16,768 bytes
  secretKey: Uint8Array; // 64B skSeed + 64B pubSeed = 128 bytes
  pkRoot: Uint8Array; // 64B SHA3-512 of full publicKey
}

export function wotsKeygen(seed64: Uint8Array): WotsKeyPair {
  if (seed64.length !== 64) {
    throw new Error('WOTS+-512 keygen requires a 64-byte (512-bit) seed');
  }
  const skSeed = sha3_512(concatBytes(seed64, new Uint8Array([0x01])));
  const pubSeed = sha3_512(concatBytes(seed64, new Uint8Array([0x02])));

  const pkParts: Uint8Array[] = [pubSeed];
  for (let i = 0; i < WOTS_LEN; i++) {
    const sk_i = prfKey(skSeed, i);
    const pk_i = chainStep(sk_i, 0, W - 1, pubSeed, i);
    pkParts.push(pk_i);
  }
  const publicKey = concatBytes(...pkParts);
  const secretKey = concatBytes(skSeed, pubSeed);
  const pkRoot = sha3_512(publicKey);

  return { publicKey, secretKey, pkRoot };
}

export function wotsSign(message: Uint8Array, secretKey: Uint8Array): Uint8Array {
  if (secretKey.length !== 128) {
    throw new Error('WOTS+-512 secret key must be 128 bytes');
  }
  const skSeed = secretKey.subarray(0, 64);
  const pubSeed = secretKey.subarray(64, 128);
  // Randomized message digest bound to per-key pubSeed
  const digest = sha3_512(concatBytes(pubSeed, message));
  const digits = base4DigitsWithChecksum(digest);

  const sigParts: Uint8Array[] = [];
  for (let i = 0; i < WOTS_LEN; i++) {
    const sk_i = prfKey(skSeed, i);
    const sig_i = chainStep(sk_i, 0, digits[i], pubSeed, i);
    sigParts.push(sig_i);
  }
  return concatBytes(...sigParts);
}

export function wotsVerify(
  signature: Uint8Array,
  message: Uint8Array,
  publicKey: Uint8Array
): boolean {
  if (signature.length !== WOTS_LEN * N || publicKey.length !== (WOTS_LEN + 1) * N) {
    return false;
  }
  const pubSeed = publicKey.subarray(0, N);
  const digest = sha3_512(concatBytes(pubSeed, message));
  const digits = base4DigitsWithChecksum(digest);

  let diff = 0;
  for (let i = 0; i < WOTS_LEN; i++) {
    const sig_i = signature.subarray(i * N, (i + 1) * N);
    const remaining = W - 1 - digits[i];
    const computedPk_i = chainStep(sig_i, digits[i], remaining, pubSeed, i);
    const expectedOffset = (i + 1) * N;
    for (let j = 0; j < N; j++) {
      diff |= computedPk_i[j] ^ publicKey[expectedOffset + j];
    }
  }
  return diff === 0;
}

export function wotsSecretHexToSeed(secretKeyHex: string): Uint8Array {
  return hexToBytes(secretKeyHex);
}
