import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import test from 'node:test';
import { bech32m } from '@scure/base';
import { recoveryWords, walletFromRecoveryWords, createQbitcoinWallet, qbitcoinAddress } from './qbitcoin';

const vectorSeed = Uint8Array.from({ length: 32 }, (_, index) => index);
const adenAddress = 'aden1zj8wr38865q28pdlkdmhytf9wjqndz4yp0365ml3z9x9nlgjpllxs30r2r9';

test('QBIT generates an ML-DSA-87 wallet from one 32-byte device RNG draw', (t) => {
  const rng = t.mock.method(globalThis.crypto, 'getRandomValues', (bytes: Uint8Array) => {
    assert.equal(bytes.length, 32);
    bytes.set(vectorSeed);
    return bytes;
  });
  const wallet = createQbitcoinWallet();
  assert.equal(rng.mock.callCount(), 1);
  assert.deepEqual(wallet.seed, vectorSeed);
  assert.equal(wallet.publicKey.length, 2592);
  assert.equal(wallet.secretKey.length, 4896);
  assert.equal(qbitcoinAddress(wallet.publicKey, 'aden'), adenAddress);

  const restored = createQbitcoinWallet(wallet.seed);
  assert.deepEqual(restored.publicKey, wallet.publicKey);
  assert.deepEqual(restored.secretKey, wallet.secretKey);
  assert.equal(rng.mock.callCount(), 1);
});

test('QBIT matches Core receiving addresses on mainnet and Aden', () => {
  const { publicKey } = createQbitcoinWallet(vectorSeed);
  const digest = createHash('sha256').update(publicKey).digest();
  const mainnet = qbitcoinAddress(publicKey, 'main');
  const aden = qbitcoinAddress(publicKey, 'aden');
  assert.equal(mainnet, 'qbc1zj8wr38865q28pdlkdmhytf9wjqndz4yp0365ml3z9x9nlgjpllxsf76jqg');
  assert.equal(aden, adenAddress);
  for (const [address, hrp] of [[mainnet, 'qbc'], [aden, 'aden']]) {
    const { prefix, words } = bech32m.decode(address);
    assert.equal(prefix, hrp);
    assert.equal(words[0], 2);
    assert.deepEqual(bech32m.fromWords(words.slice(1)), Uint8Array.from(digest));
  }
});

test('QBIT rejects incorrect seed and raw public key lengths', () => {
  for (const length of [31, 33, 64]) {
    assert.throws(() => createQbitcoinWallet(new Uint8Array(length)));
  }
  for (const length of [32, 2591, 2593, 4896]) {
    assert.throws(() => qbitcoinAddress(new Uint8Array(length), 'aden'));
  }
});

test('24 words preserve the exact QBIT key and both network addresses', () => {
  const original = createQbitcoinWallet(new Uint8Array(32));
  const words = recoveryWords(original.seed);
  assert.equal(words, [...Array(23).fill('abandon'), 'art'].join(' '));
  const recovered = walletFromRecoveryWords(words);
  assert.deepEqual(recovered.secretKey, original.secretKey);
  for (const net of ['main', 'aden'] as const) {
    assert.equal(qbitcoinAddress(recovered.publicKey, net), qbitcoinAddress(original.publicKey, net));
  }
  assert.throws(() => walletFromRecoveryWords(words.replace(/art$/, 'abandon')));
});
