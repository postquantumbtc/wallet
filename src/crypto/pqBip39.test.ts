import test from 'node:test';
import assert from 'node:assert/strict';
import { bech32m } from '@scure/base';
import {
  DETERMINISTIC_TEST_MNEMONIC_48,
  PQ_ALGORITHMS,
  deriveQuantumAddresses,
  deriveQuantumMasterRoot,
  generateQuantumMnemonic,
  inspectMnemonic,
  mnemonicFromHexEntropy,
  mnemonicFromPhysicalInput,
  signWithQuantumKey,
  verifyWithQuantumKey,
  type PqAlgorithmId,
} from './pqBip39';
import { WOTS_LEN, wotsKeygen, wotsSign, wotsVerify } from './wots';

test('WOTS+-512 pure SHA3-512 keygen, sign, and constant-time verify roundtrip', () => {
  assert.equal(WOTS_LEN, 261);
  const seed64 = new Uint8Array(64).fill(0x42);
  const kp = wotsKeygen(seed64);
  assert.equal(kp.publicKey.length, 262 * 64); // 16,768 bytes
  assert.equal(kp.secretKey.length, 128);

  const msg = new TextEncoder().encode('Bitcoin Quantum Vault TX 1');
  const sig = wotsSign(msg, kp.secretKey);
  assert.equal(sig.length, 261 * 64); // 16,704 bytes
  assert.equal(wotsVerify(sig, msg, kp.publicKey), true);

  const tampered = new TextEncoder().encode('Bitcoin Quantum Vault TX 2');
  assert.equal(wotsVerify(sig, tampered, kp.publicKey), false);
});

test('Enforces strictly 48-word 512-bit mnemonics (rejects weak 24-word / <512-bit)', () => {
  const inspection = inspectMnemonic(DETERMINISTIC_TEST_MNEMONIC_48);
  assert.equal(inspection.valid, true);
  assert.equal(inspection.wordCount, 48);
  assert.equal(inspection.entropyBits, 512);
  assert.equal(inspection.groverSecurityBits, 256);

  const weak24 =
    'abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon art';
  assert.equal(inspectMnemonic(weak24).valid, false);

  const root = deriveQuantumMasterRoot(DETERMINISTIC_TEST_MNEMONIC_48, '');
  assert.equal(root.seedHex.length, 128);
  assert.equal(root.masterKeyHex.length, 128);
  assert.equal(root.masterChainCodeHex.length, 128);
  assert.equal(root.fingerprint.length, 16); // 64-bit fingerprint
  assert.ok(root.pqXprv.startsWith('qprv'));
  assert.ok(root.pqXpub.startsWith('qpub'));
});

test('Physical entropy enforces >= 199 dice rolls and >= 512 binary bits (512-bit floor)', () => {
  const shortDice = '123456'.repeat(20); // 120 rolls (<199)
  assert.ok(mnemonicFromPhysicalInput(shortDice, 'dice', false).error);

  const validDice = '123456'.repeat(34); // 204 rolls >= 512 bits
  const res1 = mnemonicFromPhysicalInput(validDice, 'dice', false);
  const res2 = mnemonicFromPhysicalInput(validDice, 'dice', false);
  assert.equal(res1.error, null);
  assert.equal(res1.mnemonic, res2.mnemonic);
  assert.equal(inspectMnemonic(res1.mnemonic).groverSecurityBits, 256);

  const shortBin = '01'.repeat(128); // 256 bits (<512)
  assert.ok(mnemonicFromPhysicalInput(shortBin, 'binary', false).error);

  const validBin = '01'.repeat(256); // 512 bits
  const resBin = mnemonicFromPhysicalInput(validBin, 'binary', false);
  assert.equal(resBin.error, null);
  assert.equal(inspectMnemonic(resBin.mnemonic).wordCount, 48);
});

test('512-bit hex entropy roundtrip and rejection of shorter hex (<512-bit)', () => {
  assert.ok(mnemonicFromHexEntropy('00'.repeat(32)).error); // 256-bit rejected

  const hex512 =
    '0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef' +
    'fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210';
  const { mnemonic, error } = mnemonicFromHexEntropy(hex512);
  assert.equal(error, null);
  const info = inspectMnemonic(mnemonic);
  assert.equal(info.valid, true);
  assert.equal(info.entropyHex, hex512);

  const words = mnemonic.split(' ');
  words[words.length - 1] = words[words.length - 1] === 'abandon' ? 'ability' : 'abandon';
  assert.equal(inspectMnemonic(words.join(' ')).valid, false);
});

test('Generates valid 48-word 512-bit random mnemonics', () => {
  const m48 = generateQuantumMnemonic();
  const info = inspectMnemonic(m48);
  assert.equal(info.valid, true);
  assert.equal(info.wordCount, 48);
  assert.equal(info.groverSecurityBits, 256);
});

test('Derives 512-bit SHA3-512 Bech32m Witness v2 addresses and verifies PK-bound signatures across all PQ algorithms', () => {
  const algos: PqAlgorithmId[] = ['dualpq', 'mldsa87', 'slhdsa256f', 'wots'];
  const cachedRoot = deriveQuantumMasterRoot(DETERMINISTIC_TEST_MNEMONIC_48, '');

  for (const algo of algos) {
    const rows = deriveQuantumAddresses({
      mnemonic: DETERMINISTIC_TEST_MNEMONIC_48,
      masterRootOverride: cachedRoot,
      algorithm: algo,
      network: 'mainnet',
      count: 2,
    });
    assert.equal(rows.length, 2);
    assert.notEqual(rows[0].address, rows[1].address);
    assert.equal(rows[0].publicKeyBytes, PQ_ALGORITHMS[algo].pubKeyBytes);
    assert.equal(rows[0].witnessProgramHex.length, 128); // 64 bytes = 512-bit
    assert.ok(rows[0].scriptPubKeyHex.startsWith('5240')); // OP_2 PUSHBYTES_64

    const decoded = bech32m.decode(rows[0].address, 200);
    assert.equal(decoded.prefix, 'bc');
    assert.equal(decoded.words[0], 2);
    assert.equal(bech32m.fromWords(decoded.words.slice(1)).length, 64);

    const msg = `Spend ${rows[0].address} -> tx#1`;
    const sigHex = signWithQuantumKey(algo, rows[0].secretKeyHex, rows[0].publicKeyHex, msg);
    const verified = verifyWithQuantumKey(
      algo,
      rows[0].publicKeyHex,
      msg,
      sigHex,
      rows[0].address,
      'mainnet'
    );
    assert.equal(verified.signatureValid, true, `${algo} signature should verify`);
    assert.equal(verified.addressCommitValid, true, `${algo} 512-bit address should verify`);

    const wrongKey = verifyWithQuantumKey(
      algo,
      rows[1].publicKeyHex,
      msg,
      sigHex,
      rows[1].address,
      'mainnet'
    );
    assert.equal(wrongKey.signatureValid, false, `${algo} wrong PK must fail`);

    const tampered = verifyWithQuantumKey(
      algo,
      rows[0].publicKeyHex,
      msg + '!',
      sigHex,
      rows[0].address,
      'mainnet'
    );
    assert.equal(tampered.signatureValid, false, `${algo} tampered msg must fail`);

    if (algo === 'dualpq') {
      const flippedTail = sigHex.slice(0, -2) + (sigHex.endsWith('00') ? 'ff' : '00');
      const halfBroken = verifyWithQuantumKey(
        algo,
        rows[0].publicKeyHex,
        msg,
        flippedTail,
        rows[0].address,
        'mainnet'
      );
      assert.equal(halfBroken.signatureValid, false);
    }
  }
});

test('Switches Bitcoin network HRPs cleanly (bc1z / tb1z / bcrt1z)', () => {
  const cachedRoot = deriveQuantumMasterRoot(DETERMINISTIC_TEST_MNEMONIC_48, '');
  const main = deriveQuantumAddresses({
    mnemonic: DETERMINISTIC_TEST_MNEMONIC_48,
    masterRootOverride: cachedRoot,
    algorithm: 'dualpq',
    network: 'mainnet',
    count: 1,
  })[0];
  const testNet = deriveQuantumAddresses({
    mnemonic: DETERMINISTIC_TEST_MNEMONIC_48,
    masterRootOverride: cachedRoot,
    algorithm: 'dualpq',
    network: 'testnet',
    count: 1,
  })[0];
  const reg = deriveQuantumAddresses({
    mnemonic: DETERMINISTIC_TEST_MNEMONIC_48,
    masterRootOverride: cachedRoot,
    algorithm: 'dualpq',
    network: 'regtest',
    count: 1,
  })[0];

  assert.ok(main.address.startsWith('bc1z'));
  assert.ok(testNet.address.startsWith('tb1z'));
  assert.ok(reg.address.startsWith('bcrt1z'));
});
