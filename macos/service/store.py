"""Local profiles, user preferences and signed payments awaiting acknowledgement."""
from contextlib import closing
import sqlite3
import uuid
from pathlib import Path

from node import WalletError


def label(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 80 or any(ord(c) < 32 for c in value):
        raise WalletError("Enter a wallet name between 1 and 80 characters.")
    return value.strip()


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / "wallets.sqlite3")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS profiles (
                id TEXT PRIMARY KEY, network TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
                commitment TEXT, encrypted BLOB, address TEXT, ready INTEGER NOT NULL DEFAULT 0,
                UNIQUE(network, commitment));
            CREATE TABLE IF NOT EXISTS preferences (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS payments (
                network TEXT NOT NULL, wallet TEXT NOT NULL, txid TEXT NOT NULL, raw TEXT NOT NULL,
                PRIMARY KEY(network, txid));
        """)

    def pref(self, key, default=""):
        row = self.db.execute("SELECT value FROM preferences WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_pref(self, key, value):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO preferences VALUES (?,?)", (key, value))

    def add(self, network, name, kind, commitment=None, encrypted=None, address=None, uid=None):
        uid = uid or uuid.uuid4().hex
        try:
            with self.db:
                self.db.execute("INSERT INTO profiles VALUES(?,?,?,?,?,?,?,?)",
                                (uid, network, label(name), kind, commitment, encrypted, address, int(address is not None)))
                self.set_pref("selected-" + network, uid)
        except sqlite3.IntegrityError as error:
            raise WalletError("This wallet is already on this network.") from error
        return uid

    def profile(self, network, uid):
        row = self.db.execute("SELECT * FROM profiles WHERE network=? AND id=?", (network, uid)).fetchone()
        if not row:
            raise WalletError("Select a wallet on this network.")
        return row


# Older releases used the same descriptor records with a different chain identity.
# Copy only recoverable wallet data. Core reconstructs transaction history on this chain.
KEY_RECORDS = set("""flags minversion version lastopenedfeatures lastdecryptedfeatures
    activeexternalspk activeinternalspk walletdescriptor walletdescriptorcache walletdescriptorlhcache
    walletdescriptorkey walletdescriptorckey mldsa87root mldsa87cache mkey key ckey keymeta
    hdchain cscript watchs watchmeta defaultkey pool name purpose""".split())


def prepare_backup(source, destination, chain):
    uri = Path(source).resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as original, closing(sqlite3.connect(destination)) as copy:
        original.execute("PRAGMA trusted_schema=OFF")
        if original.execute("SELECT type FROM sqlite_master WHERE name='main'").fetchone() != ("table",):
            raise WalletError("Choose a Qbitcoin Core wallet backup.")
        magic = f"{original.execute('PRAGMA application_id').fetchone()[0] & 0xffffffff:08x}"
        if magic == chain.magic:
            original.backup(copy)
            return False
        if magic not in chain.legacy:
            raise WalletError("This backup belongs to a different or unrecognized network.")
        version = original.execute("PRAGMA user_version").fetchone()[0]
        copy.execute("CREATE TABLE main(key BLOB PRIMARY KEY NOT NULL, value BLOB NOT NULL)")
        copy.execute(f"PRAGMA application_id={int.from_bytes(bytes.fromhex(chain.magic), 'big', signed=True)}")
        copy.execute(f"PRAGMA user_version={version}")
        descriptors = 0
        for key, value in original.execute("SELECT key, value FROM main"):
            if not key or not isinstance(key, bytes):
                raise WalletError("Invalid wallet database record.")
            kind = key[1:1 + key[0]].decode("ascii", errors="replace")
            if kind in KEY_RECORDS:
                copy.execute("INSERT INTO main VALUES(?,?)", (key, value))
                descriptors += kind == "walletdescriptor"
        if not descriptors:
            raise WalletError("This backup contains no Qbitcoin wallet descriptors.")
        copy.commit()
        return True
