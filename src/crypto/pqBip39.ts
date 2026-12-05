import { argon2id } from '@noble/hashes/argon2.js';
import { hmac } from '@noble/hashes/hmac.js';
import { pbkdf2 } from '@noble/hashes/pbkdf2.js';
import { sha512 } from '@noble/hashes/sha2.js';
import { sha3_512, shake256 } from '@noble/hashes/sha3.js';
import { bytesToHex, concatBytes, hexToBytes, randomBytes, utf8ToBytes } from '@noble/hashes/utils.js';
import { ml_dsa87 } from '@noble/post-quantum/ml-dsa.js';
import { slh_dsa_sha2_256f } from '@noble/post-quantum/slh-dsa.js';
import { base58check, bech32m } from '@scure/base';
import { wordlist } from '@scure/bip39/wordlists/english.js';
import { wotsKeygen, wotsSign, wotsVerify } from './wots';

export type BitcoinNetwork = 'mainnet' | 'testnet' | 'regtest';
export type PqAlgorithmId = 'dualpq' | 'mldsa87' | 'slhdsa256f' | 'wots';

export interface AlgorithmSpec {
  id: PqAlgorithmId;
  name: string;
  shortName: string;
  purpose: number;
  witnessVersion: number;
  pubKeyBytes: number;
  sigBytes: number;
  reusable: boolean;
}

export const PQ_ALGORITHMS: Record<PqAlgorithmId, AlgorithmSpec> = {
  dualpq: {
    id: 'dualpq',
    name: 'Dual PQC (ML-DSA-87 + SLH-DSA-256f)',
    shortName: 'Dual PQC (Lattice + Hash)',
    purpose: 362,
    witnessVersion: 2,
    pubKeyBytes: 2656,
    sigBytes: 54483,
    reusable: true,
  },
  mldsa87: {
    id: 'mldsa87',
    name: 'ML-DSA-87 (FIPS 204 Level 5)',
    shortName: 'ML-DSA-87 (Level 5)',
    purpose: 360,
    witnessVersion: 2,
    pubKeyBytes: 2592,
    sigBytes: 4627,
    reusable: true,
  },
  slhdsa256f: {
    id: 'slhdsa256f',
    name: 'SLH-DSA-256f (FIPS 205 Pure Hash)',
    shortName: 'SLH-DSA-256f (Pure Hash)',
    purpose: 361,
    witnessVersion: 2,
    pubKeyBytes: 64,
    sigBytes: 49856,
    reusable: true,
  },
  wots: {
    id: 'wots',
    name: 'WOTS+-512 (SHA3-512 OTS)',
    shortName: 'WOTS+-512 (One-Time)',
    purpose: 363,
    witnessVersion: 2,
    pubKeyBytes: 16768,
    sigBytes: 16704,
    reusable: false,
  },
};

export const NETWORK_HRP: Record<BitcoinNetwork, { hrp: string; label: string; coinType: number }> = {
  mainnet: { hrp: 'bc', label: 'Bitcoin Mainnet (bc1...)', coinType: 0 },
  testnet: { hrp: 'tb', label: 'Bitcoin Testnet4 (tb1...)', coinType: 1 },
  regtest: { hrp: 'bcrt', label: 'Bitcoin Regtest (bcrt1...)', coinType: 1 },
};

export interface MnemonicInspection {
  valid: boolean;
  error: string | null;
  wordCount: number;
  words: string[];
  entropyHex: string;
  entropyBits: number;
  groverSecurityBits: number;
  checksumHex: string;
  checksumBits: number;
  invalidWords: string[];
}

export interface QuantumMasterRoot {
  seedHex: string;
  masterKeyHex: string;
  masterChainCodeHex: string;
  pqXprv: string;
  pqXpub: string;
  fingerprint: string;
}

export interface DerivedQuantumAddress {
  index: number;
  path: string;
  algorithm: PqAlgorithmId;
  address: string;
  witnessVersion: number;
  witnessProgramHex: string;
  scriptPubKeyHex: string;
  publicKeyHex: string;
  publicKeyBytes: number;
  secretKeyHex: string;
  secretKeyBytes: number;
  childSeedHex: string;
  reusable: boolean;
}

const base58checkSha3_512 = base58check(sha3_512);

export function encode512BitEntropyTo48Words(entropy64: Uint8Array): string {
  if (entropy64.length !== 64) {
    throw new RangeError('Exactly 64 bytes of entropy are required for a 512-bit mnemonic');
  }
  const cs = sha3_512(entropy64); // 16-bit SHA3-512 checksum (ENT/32)
  const payload = new Uint8Array(66);
  payload.set(entropy64, 0);
  payload[64] = cs[0];
  payload[65] = cs[1];

  const words: string[] = [];
  let carry = 0;
  let bits = 0;
  for (const byte of payload) {
    carry = (carry << 8) | byte;
    bits += 8;
    while (bits >= 11) {
      bits -= 11;
      words.push(wordlist[(carry >>> bits) & 0x7ff]);
      carry &= (1 << bits) - 1;
    }
  }
  return words.join(' ');
}

function decode48WordsTo512BitEntropy(words: string[]): {
  entropy: Uint8Array;
  checksumBitsBinary: string;
} {
  if (words.length !== 48) {
    throw new Error('Expected 48 words');
  }
  const bytes = new Uint8Array(66);
  let carry = 0;
  let bits = 0;
  let pos = 0;
  for (const word of words) {
    const idx = wordlist.indexOf(word);
    if (idx === -1) {
      throw new Error(`Invalid word: ${word}`);
    }
    carry = (carry << 11) | idx;
    bits += 11;
    while (bits >= 8) {
      bits -= 8;
      bytes[pos++] = (carry >>> bits) & 0xff;
    }
    carry &= (1 << bits) - 1;
  }

  const entropy = bytes.subarray(0, 64);
  const cs = sha3_512(entropy);
  if (bytes[64] !== cs[0] || bytes[65] !== cs[1]) {
    throw new Error('Invalid 512-bit checksum');
  }

  const csNum = (cs[0] << 8) | cs[1];
  return {
    entropy: Uint8Array.from(entropy),
    checksumBitsBinary: csNum.toString(2).padStart(16, '0'),
  };
}

export const DETERMINISTIC_TEST_MNEMONIC_48 = encode512BitEntropyTo48Words(new Uint8Array(64));

export function generateQuantumMnemonic(): string {
  return encode512BitEntropyTo48Words(randomBytes(64));
}

/**
 * Generates a 48-word 512-bit mnemonic from >= 512 bits of user physical entropy
 * (>= 199 D6 dice rolls or >= 512 binary flips), compressed via SHA3-512.
 */
export function mnemonicFromPhysicalInput(
  rawSequence: string,
  mode: 'dice' | 'binary',
  mixBrowserEntropy = false
): { mnemonic: string; error: string | null; bitEstimate: number } {
  const cleaned = rawSequence.replace(/\s+/g, '');
  if (mode === 'dice') {
    if (!/^[1-6]+$/.test(cleaned)) {
      return { mnemonic: '', error: 'Dice input must contain only digits 1-6.', bitEstimate: 0 };
    }
    const bitEstimate = Math.floor(cleaned.length * Math.log2(6));
    if (cleaned.length < 199) {
      return {
        mnemonic: '',
        error: `Full 512-bit entropy (256-bit Grover) requires at least 199 dice rolls (currently ${cleaned.length} rolls ≈ ${bitEstimate} bits).`,
        bitEstimate,
      };
    }
    const baseInput = concatBytes(
      utf8ToBytes(`PQ-DiceEntropy-512-V2:${cleaned}`),
      mixBrowserEntropy ? randomBytes(64) : new Uint8Array(0)
    );
    return { mnemonic: encode512BitEntropyTo48Words(sha3_512(baseInput)), error: null, bitEstimate };
  }

  if (!/^[01]+$/.test(cleaned)) {
    return { mnemonic: '', error: 'Binary input must contain only 0 and 1 characters.', bitEstimate: 0 };
  }
  const bitEstimate = cleaned.length;
  if (cleaned.length < 512) {
    return {
      mnemonic: '',
      error: `Full 512-bit entropy (256-bit Grover) requires at least 512 bits (currently ${cleaned.length} bits).`,
      bitEstimate,
    };
  }
  const baseInput = concatBytes(
    utf8ToBytes(`PQ-BinaryEntropy-512-V2:${cleaned}`),
    mixBrowserEntropy ? randomBytes(64) : new Uint8Array(0)
  );
  return { mnemonic: encode512BitEntropyTo48Words(sha3_512(baseInput)), error: null, bitEstimate };
}

export function normalizeMnemonic(raw: string): string {
  return raw
    .trim()
    .toLowerCase()
    .replace(/\s+/g, ' ');
}

export function inspectMnemonic(rawMnemonic: string): MnemonicInspection {
  const normalized = normalizeMnemonic(rawMnemonic);
  const words = normalized ? normalized.split(' ') : [];
  const invalidWords = words.filter((w) => !wordlist.includes(w));

  if (!normalized) {
    return {
      valid: false,
      error: 'Enter or generate a 48-word 512-bit recovery phrase.',
      wordCount: 0,
      words: [],
      entropyHex: '',
      entropyBits: 0,
      groverSecurityBits: 0,
      checksumHex: '',
      checksumBits: 0,
      invalidWords: [],
    };
  }

  if (invalidWords.length > 0) {
    return {
      valid: false,
      error: `Invalid word(s): ${invalidWords.slice(0, 4).join(', ')}`,
      wordCount: words.length,
      words,
      entropyHex: '',
      entropyBits: 0,
      groverSecurityBits: 0,
      checksumHex: '',
      checksumBits: 0,
      invalidWords,
    };
  }

  if (words.length !== 48) {
    return {
      valid: false,
      error: `256-bit Grover security requires exactly 48 words (512-bit entropy); currently ${words.length} word(s).`,
      wordCount: words.length,
      words,
      entropyHex: '',
      entropyBits: 0,
      groverSecurityBits: 0,
      checksumHex: '',
      checksumBits: 0,
      invalidWords: [],
    };
  }

  try {
    const { entropy, checksumBitsBinary } = decode48WordsTo512BitEntropy(words);
    return {
      valid: true,
      error: null,
      wordCount: 48,
      words,
      entropyHex: bytesToHex(entropy),
      entropyBits: 512,
      groverSecurityBits: 256,
      checksumHex: checksumBitsBinary,
      checksumBits: 16,
      invalidWords: [],
    };
  } catch {
    return {
      valid: false,
      error: 'Invalid 48-word 512-bit checksum.',
      wordCount: 48,
      words,
      entropyHex: '',
      entropyBits: 0,
      groverSecurityBits: 0,
      checksumHex: '',
      checksumBits: 0,
      invalidWords: [],
    };
  }
}

export function mnemonicFromHexEntropy(hexInput: string): { mnemonic: string; error: string | null } {
  const clean = hexInput.trim().toLowerCase().replace(/^0x/, '').replace(/\s+/g, '');
  if (!/^[0-9a-f]+$/.test(clean)) {
    return { mnemonic: '', error: 'Entropy must contain only hexadecimal characters (0-9, a-f).' };
  }
  if (clean.length !== 128) {
    return {
      mnemonic: '',
      error: `512-bit entropy requires exactly 128 hex characters (currently ${clean.length}).`,
    };
  }
  return { mnemonic: encode512BitEntropyTo48Words(hexToBytes(clean)), error: null };
}

function mnemonicTo512Seed(normalizedMnemonic: string, passphrase: string): Uint8Array {
  const pbkdfSeed = pbkdf2(
    sha512,
    normalizedMnemonic.normalize('NFKD'),
    ('mnemonic-pq512:' + passphrase).normalize('NFKD'),
    { c: 2048, dkLen: 64 }
  );

  // Full 512-bit SHA3-512 domain salt + memory-hard Argon2id (32 MiB, t=3)
  const salt = sha3_512(utf8ToBytes(`PQ-Argon2id-512-V2:${passphrase.normalize('NFKD')}`));
  return argon2id(pbkdfSeed, salt, { t: 3, m: 32768, p: 1, dkLen: 64 });
}

export function deriveQuantumMasterRoot(mnemonic: string, passphrase = ''): QuantumMasterRoot {
  const normalized = normalizeMnemonic(mnemonic);
  const seedBytes = mnemonicTo512Seed(normalized, passphrase);

  const masterKey = hmac(sha3_512, utf8ToBytes('Quantum Bitcoin HD Key SHA3-512'), seedBytes);
  const masterChainCode = hmac(sha3_512, utf8ToBytes('Quantum Bitcoin Chain SHA3-512'), seedBytes);

  const fingerprintBytes = sha3_512(masterKey).subarray(0, 8);
  const fingerprint = bytesToHex(fingerprintBytes);

  const xprvPayload = new Uint8Array(142);
  xprvPayload.set([0x2c, 0xef, 0x8a, 0xfe], 0); // qprv
  xprvPayload[4] = 0;
  xprvPayload.set([0, 0, 0, 0], 5);
  xprvPayload.set([0, 0, 0, 0], 9);
  xprvPayload.set(masterChainCode, 13);
  xprvPayload[77] = 0x00;
  xprvPayload.set(masterKey, 78);

  const masterPubCommitment = sha3_512(concatBytes(utf8ToBytes('pqpub512:'), masterKey));
  const xpubPayload = new Uint8Array(142);
  xpubPayload.set([0x2c, 0xef, 0xba, 0xe9], 0); // qpub
  xpubPayload[4] = 0;
  xpubPayload.set([0, 0, 0, 0], 5);
  xpubPayload.set([0, 0, 0, 0], 9);
  xpubPayload.set(masterChainCode, 13);
  xpubPayload[77] = 0x02;
  xpubPayload.set(masterPubCommitment, 78);

  return {
    seedHex: bytesToHex(seedBytes),
    masterKeyHex: bytesToHex(masterKey),
    masterChainCodeHex: bytesToHex(masterChainCode),
    pqXprv: base58checkSha3_512.encode(xprvPayload),
    pqXpub: base58checkSha3_512.encode(xpubPayload),
    fingerprint,
  };
}

function serializeU32BE(n: number): Uint8Array {
  const out = new Uint8Array(4);
  out[0] = (n >>> 24) & 0xff;
  out[1] = (n >>> 16) & 0xff;
  out[2] = (n >>> 8) & 0xff;
  out[3] = n & 0xff;
  return out;
}

function derivePathKey512(
  masterKey64: Uint8Array,
  masterChainCode64: Uint8Array,
  segments: number[]
): { key: Uint8Array; chainCode: Uint8Array } {
  let k = masterKey64;
  let c = masterChainCode64;
  for (const seg of segments) {
    const idxBytes = serializeU32BE(seg >>> 0);
    const dataK = concatBytes(new Uint8Array([0x01]), k, idxBytes);
    const dataC = concatBytes(new Uint8Array([0x02]), k, idxBytes);
    k = hmac(sha3_512, c, dataK);
    c = hmac(sha3_512, c, dataC);
  }
  return { key: k, chainCode: c };
}

function taggedWitnessCommitment512(domainTag: string, publicKey: Uint8Array): Uint8Array {
  const tagHash = sha3_512(utf8ToBytes(domainTag));
  return sha3_512(concatBytes(tagHash, tagHash, publicKey));
}

export function encodeBitcoinBech32m(
  network: BitcoinNetwork,
  witnessVersion: number,
  programBytes: Uint8Array
): string {
  const { hrp } = NETWORK_HRP[network];
  const words = [witnessVersion, ...bech32m.toWords(programBytes)];
  return bech32m.encode(hrp, words, 200);
}

function buildLockingScriptHex(witnessVersion: number, programBytes: Uint8Array): string {
  const opVer = witnessVersion === 0 ? 0x00 : 0x50 + witnessVersion; // OP_2 = 0x52
  const script = new Uint8Array(2 + programBytes.length);
  script[0] = opVer;
  script[1] = programBytes.length;
  script.set(programBytes, 2);
  return bytesToHex(script);
}

export interface DerivationOptions {
  mnemonic: string;
  passphrase?: string;
  masterRootOverride?: QuantumMasterRoot;
  algorithm: PqAlgorithmId;
  network: BitcoinNetwork;
  account?: number;
  change?: number;
  startIndex?: number;
  count?: number;
  customPurpose?: number;
  customCoinType?: number;
}

export function deriveQuantumAddresses(opts: DerivationOptions): DerivedQuantumAddress[] {
  const {
    mnemonic,
    passphrase = '',
    masterRootOverride,
    algorithm,
    network,
    account = 0,
    change = 0,
    startIndex = 0,
    count = 20,
    customPurpose,
    customCoinType,
  } = opts;

  const spec = PQ_ALGORITHMS[algorithm];
  const netInfo = NETWORK_HRP[network];
  const purpose = customPurpose ?? spec.purpose;
  const coinType = customCoinType ?? netInfo.coinType;

  const root = masterRootOverride ?? deriveQuantumMasterRoot(mnemonic, passphrase);
  const masterKey = hexToBytes(root.masterKeyHex);
  const masterChain = hexToBytes(root.masterChainCodeHex);

  const HARDENED = 0x80000000;
  const branch = derivePathKey512(masterKey, masterChain, [
    purpose | HARDENED,
    coinType | HARDENED,
    account | HARDENED,
    change | HARDENED,
  ]);

  const results: DerivedQuantumAddress[] = [];
  for (let offset = 0; offset < count; offset++) {
    const idx = startIndex + offset;
    const path = `m/${purpose}'/${coinType}'/${account}'/${change}'/${idx}'`;
    const child = derivePathKey512(branch.key, branch.chainCode, [idx | HARDENED]);

    let publicKey: Uint8Array;
    let secretKey: Uint8Array;
    let witnessProgram: Uint8Array;
    let childSeedHex: string;

    if (algorithm === 'mldsa87') {
      const xi = sha3_512(concatBytes(utf8ToBytes('ML-DSA-87/'), child.key, child.chainCode)).subarray(0, 32);
      const kp = ml_dsa87.keygen(xi);
      publicKey = kp.publicKey;
      secretKey = kp.secretKey;
      witnessProgram = taggedWitnessCommitment512('BIP360/ML-DSA-87/SHA3-512', publicKey);
      childSeedHex = bytesToHex(child.key);
    } else if (algorithm === 'slhdsa256f') {
      const seed96 = shake256(
        concatBytes(utf8ToBytes('SLH-DSA-SHA2-256f/'), child.key, child.chainCode),
        { dkLen: 96 }
      );
      const kp = slh_dsa_sha2_256f.keygen(seed96);
      publicKey = kp.publicKey;
      secretKey = kp.secretKey;
      witnessProgram = taggedWitnessCommitment512('BIP360/SLH-DSA-256f/SHA3-512', publicKey);
      childSeedHex = bytesToHex(seed96);
    } else if (algorithm === 'dualpq') {
      const xi = sha3_512(
        concatBytes(utf8ToBytes('DualPQC/ML-DSA-87/'), child.key, child.chainCode)
      ).subarray(0, 32);
      const seed96 = shake256(
        concatBytes(utf8ToBytes('DualPQC/SLH-DSA-256f/'), child.key, child.chainCode),
        { dkLen: 96 }
      );
      const mldsaKp = ml_dsa87.keygen(xi);
      const slhKp = slh_dsa_sha2_256f.keygen(seed96);
      publicKey = concatBytes(mldsaKp.publicKey, slhKp.publicKey);
      secretKey = concatBytes(mldsaKp.secretKey, slhKp.secretKey);
      witnessProgram = taggedWitnessCommitment512('BIP360/DualPQC-L5/SHA3-512', publicKey);
      childSeedHex = bytesToHex(child.key);
    } else {
      const seed64 = sha3_512(concatBytes(utf8ToBytes('WOTS+-512/'), child.key, child.chainCode));
      const kp = wotsKeygen(seed64);
      publicKey = kp.publicKey;
      secretKey = kp.secretKey;
      witnessProgram = taggedWitnessCommitment512('BIP360/WOTS+-512/SHA3-512', publicKey);
      childSeedHex = bytesToHex(seed64);
    }

    const address = encodeBitcoinBech32m(network, spec.witnessVersion, witnessProgram);

    results.push({
      index: idx,
      path,
      algorithm,
      address,
      witnessVersion: spec.witnessVersion,
      witnessProgramHex: bytesToHex(witnessProgram),
      scriptPubKeyHex: buildLockingScriptHex(spec.witnessVersion, witnessProgram),
      publicKeyHex: bytesToHex(publicKey),
      publicKeyBytes: publicKey.length,
      secretKeyHex: bytesToHex(secretKey),
      secretKeyBytes: secretKey.length,
      childSeedHex,
      reusable: spec.reusable,
    });
  }

  return results;
}

const MLDSA87_SIG_BYTES = 4627;
const MLDSA87_PK_BYTES = 2592;
const MLDSA87_SK_BYTES = 4896;

function boundSignDigest(pkBytes: Uint8Array, msgBytes: Uint8Array): Uint8Array {
  return sha3_512(concatBytes(utf8ToBytes('BIP360-L5-MSG-V2:'), pkBytes, msgBytes));
}

export function signWithQuantumKey(
  algorithm: PqAlgorithmId,
  secretKeyHex: string,
  publicKeyHex: string,
  messageText: string
): string {
  const msgBytes = utf8ToBytes(messageText);
  const sk = hexToBytes(secretKeyHex);
  const pk = hexToBytes(publicKeyHex);
  const boundMsg = boundSignDigest(pk, msgBytes);

  if (algorithm === 'mldsa87') {
    return bytesToHex(ml_dsa87.sign(boundMsg, sk));
  }
  if (algorithm === 'slhdsa256f') {
    return bytesToHex(slh_dsa_sha2_256f.sign(boundMsg, sk));
  }
  if (algorithm === 'dualpq') {
    const mldsaSk = sk.subarray(0, MLDSA87_SK_BYTES);
    const slhSk = sk.subarray(MLDSA87_SK_BYTES);
    const sig1 = ml_dsa87.sign(boundMsg, mldsaSk);
    const sig2 = slh_dsa_sha2_256f.sign(boundMsg, slhSk);
    return bytesToHex(concatBytes(sig1, sig2));
  }
  return bytesToHex(wotsSign(boundMsg, sk));
}

export function verifyWithQuantumKey(
  algorithm: PqAlgorithmId,
  publicKeyHex: string,
  messageText: string,
  signatureHex: string,
  expectedAddress?: string,
  network: BitcoinNetwork = 'mainnet'
): { signatureValid: boolean; addressCommitValid: boolean } {
  try {
    const msgBytes = utf8ToBytes(messageText);
    const pk = hexToBytes(publicKeyHex);
    const sig = hexToBytes(signatureHex.trim());
    const boundMsg = boundSignDigest(pk, msgBytes);

    let signatureValid = false;
    if (algorithm === 'mldsa87') {
      signatureValid = ml_dsa87.verify(sig, boundMsg, pk);
    } else if (algorithm === 'slhdsa256f') {
      signatureValid = slh_dsa_sha2_256f.verify(sig, boundMsg, pk);
    } else if (algorithm === 'dualpq') {
      if (pk.length <= MLDSA87_PK_BYTES || sig.length <= MLDSA87_SIG_BYTES) {
        return { signatureValid: false, addressCommitValid: false };
      }
      const mldsaPk = pk.subarray(0, MLDSA87_PK_BYTES);
      const slhPk = pk.subarray(MLDSA87_PK_BYTES);
      const mldsaSig = sig.subarray(0, MLDSA87_SIG_BYTES);
      const slhSig = sig.subarray(MLDSA87_SIG_BYTES);
      signatureValid =
        ml_dsa87.verify(mldsaSig, boundMsg, mldsaPk) &&
        slh_dsa_sha2_256f.verify(slhSig, boundMsg, slhPk);
    } else {
      signatureValid = wotsVerify(sig, boundMsg, pk);
    }

    let addressCommitValid = true;
    if (expectedAddress) {
      const spec = PQ_ALGORITHMS[algorithm];
      const tag =
        algorithm === 'mldsa87'
          ? 'BIP360/ML-DSA-87/SHA3-512'
          : algorithm === 'slhdsa256f'
            ? 'BIP360/SLH-DSA-256f/SHA3-512'
            : algorithm === 'dualpq'
              ? 'BIP360/DualPQC-L5/SHA3-512'
              : 'BIP360/WOTS+-512/SHA3-512';
      const program = taggedWitnessCommitment512(tag, pk);
      const recomputed = encodeBitcoinBech32m(network, spec.witnessVersion, program);
      addressCommitValid = recomputed === expectedAddress;
    }

    return { signatureValid, addressCommitValid };
  } catch {
    return { signatureValid: false, addressCommitValid: false };
  }
}
