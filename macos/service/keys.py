"""Opaque ML-DSA-87 keys. Private material only crosses the local process boundary."""
import ctypes as c
import hashlib
from pathlib import Path
import re
import struct

from node import WalletError

MAX_KEY_SIZE = 32768
BACKUP_HEADER = b"Qbitcoin Wallet encrypted key backup v1\n"
HEX_KEY = re.compile(rb"(?:[0-9a-fA-F]{64}|[0-9a-fA-F]{9792})")
PEM_HEADERS = (b"-----BEGIN PRIVATE KEY-----", b"-----BEGIN ENCRYPTED PRIVATE KEY-----")


def private_key_text(value):
    if isinstance(value, str) and len(value) <= MAX_KEY_SIZE and value.isascii():
        data = value.strip().encode("ascii")
        if HEX_KEY.fullmatch(data) or data.startswith((*PEM_HEADERS, BACKUP_HEADER)):
            return data
    raise WalletError("Enter a hexadecimal ML-DSA-87 seed or private key, or paste a PKCS#8 PEM private key.")


def read_key_file(path):
    with Path(path).open("rb") as source:
        data = source.read(MAX_KEY_SIZE + 1)
    if not data or len(data) > MAX_KEY_SIZE:
        raise WalletError("Choose a valid ML-DSA-87 private key file.")
    return data


def compact_size(n):
    if n < 253:
        return bytes([n])
    if n <= 65535:
        return b"\xfd" + struct.pack("<H", n)
    return b"\xfe" + struct.pack("<I", n)


class Signer:
    def __init__(self, library):
        self.lib = c.CDLL(str(library))
        ptr, buf, num = c.c_void_p, c.c_char_p, c.c_int
        for name, result, args in (
            ("raw", ptr, [buf, num]), ("decode", ptr, [buf, num, buf, num]),
            ("free", None, [ptr]), ("public", num, [ptr, ptr]),
            ("encrypt", num, [ptr, buf, num, ptr, num]),
            ("sign", num, [ptr, buf, num, buf, num, ptr, num])):
            fn = getattr(self.lib, "qw_" + name)
            fn.restype, fn.argtypes = result, args

    def open(self, data, password=""):
        stripped = data.strip()
        if HEX_KEY.fullmatch(stripped):
            data = bytes.fromhex(stripped.decode("ascii"))
        if len(data) in (32, 4896) and not stripped.startswith(PEM_HEADERS):
            handle = self.lib.qw_raw(data, len(data))
        else:
            if stripped.startswith(PEM_HEADERS):
                data = stripped
            encoded = password.encode()
            handle = self.lib.qw_decode(data, len(data), encoded, len(encoded))
        if not handle:
            raise WalletError("Could not open this ML-DSA-87 private key. Check the key and its password.")
        return Key(self.lib, handle)


class Key:
    def __init__(self, lib, handle):
        self.lib, self.handle = lib, handle

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.lib.qw_free(self.handle)
        self.handle = None

    def commitment(self):
        pub = c.create_string_buffer(2592)
        if not self.lib.qw_public(self.handle, pub):
            raise WalletError("Could not derive the public key.")
        return hashlib.sha256(pub.raw).hexdigest()

    def encrypt(self, password):
        encoded = password.encode()
        if not encoded:
            raise WalletError("Enter a wallet password.")
        buf = c.create_string_buffer(16384)
        n = self.lib.qw_encrypt(self.handle, encoded, len(encoded), buf, len(buf))
        if n <= 0:
            raise WalletError("Could not encrypt the wallet key.")
        return buf.raw[:n]

    def sign(self, raw_hex, coins):
        raw = bytes.fromhex(raw_hex)
        prev = bytearray(compact_size(len(coins)))
        for amount, script_hex in coins:
            script = bytes.fromhex(script_hex)
            prev.extend(struct.pack("<q", amount) + compact_size(len(script)) + script)
        buf = c.create_string_buffer(len(raw) + 7400 * len(coins) + 16)
        n = self.lib.qw_sign(self.handle, raw, len(raw), bytes(prev), len(prev), buf, len(buf))
        if n <= 0:
            raise WalletError("The wallet could not sign every input of this payment.")
        return buf.raw[:n].hex()
