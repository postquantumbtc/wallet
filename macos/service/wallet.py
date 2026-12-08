import base64
import http.client
import os
import re
import shutil
import sqlite3
import tempfile
import time
import uuid
from decimal import Decimal
from pathlib import Path

from keys import BACKUP_HEADER, MAX_KEY_SIZE
from node import RPCError, WalletError, connection_status
from store import label, prepare_backup

UNIT = 100_000_000


def sat(value):
    exact = Decimal(str(value)) * UNIT
    if exact != exact.to_integral_value():
        raise WalletError("Core returned an invalid monetary amount.")
    return int(exact)


def amount(text):
    if not isinstance(text, str) or not re.fullmatch(r"(?:0|[1-9]\d{0,7})(?:\.\d{1,8})?", text, re.ASCII):
        raise WalletError("Enter a positive QBIT amount with up to eight decimal places.")
    n = sat(text)
    if not 0 < n <= 21_000_000 * UNIT:
        raise WalletError("The amount is outside the QBIT range.")
    return n


class Wallet:
    def __init__(self, store, signer, rpc, walletdir):
        self.store, self.signer, self.rpc, self.walletdir = store, signer, rpc, Path(walletdir)
        self.chain = rpc.chain
        self.net = self.chain.name
        self.draft = None
        self.next_retry = 0

    def selected(self):
        return self.store.pref("selected-" + self.net)

    def select(self, uid):
        self.store.profile(self.net, uid)
        self.store.set_pref("selected-" + self.net, uid)
        self.draft = None

    def rename(self, uid, name):
        with self.store.db:
            self.store.db.execute("UPDATE profiles SET name=? WHERE network=? AND id=?", (label(name), self.net, uid))

    def fixed(self, name, password, data, file_password="", *, kind="words", expected=None):
        label(name)
        if not password:
            raise WalletError("Enter a wallet password.")
        with self.signer.open(data, file_password) as key:
            commitment = key.commitment()
            if expected is not None and commitment != expected:
                raise WalletError("The key does not match the receiving address in this backup.")
            if kind == "reserve" and commitment != self.chain.reserve:
                raise WalletError("This key does not own the block-one reserve on the selected network.")
            encrypted = key.encrypt(password)
        self.store.add(self.net, name, kind, commitment, encrypted)
        self.draft = None

    def import_private_key(self, name, password, data, key_password):
        if not data.startswith(BACKUP_HEADER):
            self.fixed(name, password, data, key_password, kind="key")
            return
        header, _, pem = data[len(BACKUP_HEADER):].partition(b"\n")
        metadata = header.split()
        if len(metadata) != 3:
            raise WalletError("The wallet backup header is invalid.")
        genesis, kind, commitment = metadata
        if genesis != self.chain.genesis.encode():
            raise WalletError("This backup belongs to a different network.")
        if (len(data) > MAX_KEY_SIZE or kind not in (b"words", b"key", b"reserve") or
                not re.fullmatch(rb"[0-9a-f]{64}", commitment) or
                not pem.startswith(b"-----BEGIN ENCRYPTED PRIVATE KEY-----\n")):
            raise WalletError("The encrypted wallet backup is invalid.")
        self.fixed(name, password, pem, key_password, kind=kind.decode("ascii"), expected=commitment.decode("ascii"))

    def restore(self, name, path, password):
        with Path(path).open("rb") as source:
            if source.read(len(BACKUP_HEADER)) == BACKUP_HEADER:
                data = BACKUP_HEADER + source.read(MAX_KEY_SIZE + 1 - len(BACKUP_HEADER))
                self.import_private_key(name, password, data, password)
                return
        self.restore_core(name, path, password)

    def ensure_loaded(self, profile):
        uid = profile["id"]
        needs_import = not profile["ready"]
        try:
            info = self.rpc.call("getwalletinfo", wallet=uid)
        except RPCError as error:
            if error.code != -18:
                raise
            names = {w["name"] for w in self.rpc.call("listwalletdir")["wallets"]}
            if uid in names:
                self.rpc.call("loadwallet", [uid, False], timeout=600)
                needs_import = True
            elif profile["commitment"]:
                self.rpc.call("createwallet", {"wallet_name": uid, "disable_private_keys": True, "blank": True,
                                              "load_on_startup": False})
                needs_import = True
                with self.store.db:
                    self.store.db.execute("UPDATE profiles SET ready=0 WHERE id=?", (uid,))
            else:
                raise WalletError("This Core wallet file is missing. Restore its backup.")
            info = self.rpc.call("getwalletinfo", wallet=uid)
        if profile["commitment"] and needs_import:
            if info["private_keys_enabled"]:
                raise WalletError("The local receiving descriptor wallet has unexpected keys.")
            desc = self.rpc.call("getdescriptorinfo", ["mldsa87(" + profile["commitment"] + ")"])["descriptor"]
            address, = self.rpc.call("deriveaddresses", [desc])
            if not self.rpc.call("getaddressinfo", [address], uid)["ismine"]:
                result, = self.rpc.call("importdescriptors", [[{"desc": desc, "timestamp": 0}]], uid, timeout=86400)
                if not result.get("success"):
                    raise WalletError("Core could not scan the receiving address.")
            with self.store.db:
                self.store.db.execute("UPDATE profiles SET address=?, ready=1 WHERE id=?", (address, uid))
        return self.rpc.call("getwalletinfo", wallet=uid)

    def restore_core(self, name, path, password):
        label(name)
        self.rpc.verify()
        uid = uuid.uuid4().hex
        with tempfile.TemporaryDirectory(dir=self.store.root) as temp:
            copy = Path(temp) / "restore.dat"
            try:
                legacy = prepare_backup(path, copy, self.chain)
            except sqlite3.DatabaseError as error:
                raise WalletError("Choose a readable Qbitcoin Core SQLite wallet backup.") from error
            try:
                self.rpc.call("restorewallet", [uid, str(copy), False], timeout=86400)
                info = self.rpc.call("getwalletinfo", wallet=uid)
                kind = "core" if info["private_keys_enabled"] else "watch"
                if kind == "core":
                    if not password:
                        raise WalletError("Enter the backup password, or choose a password for an unencrypted backup.")
                    if "unlocked_until" not in info:
                        self.rpc.call("encryptwallet", [password], uid)
                    self.rpc.call("walletpassphrase", [password, 86400 if legacy else 60], uid)
                try:
                    address = self.restore_address(uid, kind == "core")
                    if legacy:
                        self.rpc.call("rescanblockchain", [0], uid, timeout=86400)
                finally:
                    if kind == "core":
                        self.rpc.call("walletlock", wallet=uid)
                self.store.add(self.net, name, kind, address=address, uid=uid)
                self.draft = None
            except Exception:
                # The randomly generated destination belongs exclusively to this failed import.
                loaded = self.rpc.call("listwallets")
                if uid in loaded:
                    self.rpc.call("unloadwallet", [uid, False])
                candidate = self.walletdir / uid
                if candidate.is_dir():
                    shutil.rmtree(candidate)
                raise

    def restore_address(self, uid, has_keys):
        try:
            return self.rpc.call("getnewaddress", wallet=uid)
        except RPCError:
            pass
        for record in self.rpc.call("listreceivedbyaddress", [0, True], uid) + self.rpc.call("listunspent", [0], uid):
            if record.get("address"):
                return record["address"]
        # A backup can have receiving descriptors without an active key pool.
        # Ranged ML-DSA public commitments alone cannot derive new child keys.
        for desc in self.rpc.call("listdescriptors", [has_keys], uid)["descriptors"]:
            if desc.get("internal"):
                continue
            args = [desc["desc"]]
            if "range" in desc:
                start = desc["range"][0]
                args.append([start, start])
            try:
                addresses = self.rpc.call("deriveaddresses", args)
            except RPCError:
                continue
            if addresses and self.rpc.call("getaddressinfo", [addresses[0]], uid)["ismine"]:
                return addresses[0]
        if has_keys:
            raise WalletError("The backup has no usable Qbitcoin receiving address.")
        return None

    def backup(self, uid, path):
        profile = self.store.profile(self.net, uid)
        path = Path(path)
        if path.resolve().is_relative_to(self.store.root.resolve()):
            raise WalletError("Choose a backup destination outside the application data folder.")
        with tempfile.TemporaryDirectory(dir=path.parent) as temp:
            target = Path(temp) / "backup.dat"
            if profile["encrypted"]:
                metadata = " ".join([self.chain.genesis, profile["kind"], profile["commitment"]]).encode()
                encoded = base64.b64encode(profile["encrypted"])
                lines = [encoded[i:i + 64] for i in range(0, len(encoded), 64)]
                target.write_bytes(BACKUP_HEADER + metadata + b"\n-----BEGIN ENCRYPTED PRIVATE KEY-----\n" +
                                   b"\n".join(lines) + b"\n-----END ENCRYPTED PRIVATE KEY-----\n")
            else:
                self.rpc.verify()
                self.ensure_loaded(profile)
                self.rpc.call("backupwallet", [str(target)], uid, timeout=600)
            os.chmod(target, 0o600)
            os.replace(target, path)

    def validate(self, address):
        if not isinstance(address, str) or not 10 <= len(address) <= 90:
            raise WalletError("Enter a valid address for the selected network.")
        result = self.rpc.call("validateaddress", [address])
        if not result["isvalid"] or result.get("witness_version") != 2 or len(result.get("witness_program", "")) != 64:
            raise WalletError("Enter a Qbitcoin address for the selected network.")
        return result["address"]

    def swap(self, address):
        if address:
            self.rpc.verify()
            address = self.validate(address.strip())
        self.store.set_pref("swap-" + self.net, address)
        self.draft = None

    def connection(self):
        self.rpc.verify()
        chain = self.rpc.call("getblockchaininfo")
        if chain["chain"] != self.net:
            raise WalletError("The local node is on a different network.")
        return connection_status(chain, self.rpc.call("getpeerinfo")), chain

    def available(self, profile):
        if profile["kind"] == "watch":
            return {}
        uid = profile["id"]
        locked = {(u["txid"], u["vout"]) for u in self.rpc.call("listlockunspent", wallet=uid)}
        fixed_script = "5220" + profile["commitment"] if profile["commitment"] else None
        return {(u["txid"], u["vout"]): (sat(u["amount"]), u["scriptPubKey"])
                for u in self.rpc.call("listunspent", [0, 9999999, [], False], uid)
                if fixed_script is None or u["scriptPubKey"] == fixed_script
                if u["safe"] and u.get("solvable", True) and (u["txid"], u["vout"]) not in locked}

    @staticmethod
    def scanned(info, chain):
        return info.get("scanning") is False and info["lastprocessedblock"]["hash"] == chain["bestblockhash"]

    def pending(self, uid):
        return self.store.db.execute("SELECT * FROM payments WHERE network=? AND wallet=?", (self.net, uid)).fetchall()

    def reconcile(self):
        now = time.monotonic()
        if now < self.next_retry:
            return
        self.next_retry = now + 8
        rows = self.store.db.execute("SELECT DISTINCT wallet FROM payments WHERE network=?", (self.net,)).fetchall()
        if not rows:
            return
        status, chain = self.connection()
        if status == "Ready":
            for (uid,) in rows:
                if self.scanned(self.ensure_loaded(self.store.profile(self.net, uid)), chain):
                    self.retry(uid)

    def retry(self, uid):
        for payment in self.pending(uid):
            txid = payment["txid"]
            try:
                tx = self.rpc.call("gettransaction", [txid], uid)
                known = tx["confirmations"] != 0 or tx.get("in_mempool", False)
            except RPCError as error:
                if error.code != -5:
                    raise
                known = False
            if not known:
                try:
                    known = bool(self.rpc.call("getmempoolentry", [txid]))
                except RPCError as error:
                    if error.code != -5:
                        raise
            if not known:
                try:
                    known = self.rpc.call("sendrawtransaction", [payment["raw"]]) == txid
                except RPCError as error:
                    known = error.code == -27  # already in the active chain
            if known:
                with self.store.db:
                    self.store.db.execute("DELETE FROM payments WHERE network=? AND txid=?", (self.net, txid))

    def state(self, history_count=20, history_skip=0):
        uid = self.selected()
        rows = self.store.db.execute("SELECT id,name,kind FROM profiles WHERE network=? ORDER BY rowid", (self.net,))
        result = dict(network=self.net, profiles=[dict(r) for r in rows], selected=uid,
                      swap=self.store.pref("swap-" + self.net), status="Connecting", height=None,
                      address=None, balance=None, history=[], hasOlderHistory=False, pendingBroadcast=False)
        profile = self.store.profile(self.net, uid) if uid else None
        if profile:
            result["address"] = profile["address"]
        try:
            result["status"], chain = self.connection()
            result["height"] = chain["blocks"]
            if not profile:
                return result
            info = self.ensure_loaded(profile)
            profile = self.store.profile(self.net, uid)
            result["address"] = profile["address"]
            if not self.scanned(info, chain) and result["status"] == "Ready":
                result["status"] = "Syncing"
            result["pendingBroadcast"] = bool(self.pending(uid))
            amounts = self.rpc.call("getbalances", wallet=uid)["mine"]
            result["balance"] = dict(spendable=sum(v[0] for v in self.available(profile).values()),
                                     pending=sat(amounts["untrusted_pending"]), immature=sat(amounts["immature"]))
            count = max(1, min(100, int(history_count)))
            skip = max(0, int(history_skip))
            entries = self.rpc.call("listtransactions", ["*", count + 1, skip], uid)[::-1]
            result["hasOlderHistory"] = len(entries) > count
            for tx in entries[:count]:
                result["history"].append(dict(txid=tx["txid"], category=tx["category"], amount=sat(tx["amount"]),
                                              confirmations=tx["confirmations"], time=tx["time"],
                                              abandoned=tx.get("abandoned", False)))
        except WalletError as error:
            result["status"] = "Connecting"
            result["problem"] = str(error)
        except (OSError, RPCError, ValueError, http.client.HTTPException):
            result["status"] = "Connecting"
        return result

    def spend_context(self, uid):
        profile = self.store.profile(self.net, uid)
        status, chain = self.connection()
        info = self.ensure_loaded(profile)
        if status != "Ready" or not self.scanned(info, chain):
            raise WalletError("Wait for the network connection and wallet scan to finish.")
        if profile["kind"] == "watch":
            raise WalletError("This wallet is watch only.")
        if self.pending(uid):
            raise WalletError("The previous payment is awaiting broadcast acknowledgement.")
        return self.store.profile(self.net, uid), self.available(profile)

    def prepare(self, uid, recipient, value, saved=False):
        self.draft = None
        n = amount(value)
        profile, coins = self.spend_context(uid)
        address = self.validate(self.store.pref("swap-" + self.net) if saved else recipient.strip())
        balance = sum(v[0] for v in coins.values())
        if n > balance:
            raise WalletError("The amount exceeds the spendable balance.")
        raw = self.rpc.call("createrawtransaction", [[], [{address: value}]])
        options = {"include_unsafe": False}
        if profile["commitment"] or not any(
            d["active"] and d.get("internal") for d in self.rpc.call("listdescriptors", wallet=uid)["descriptors"]
        ):
            options["change_address"] = profile["address"]
        try:
            funded = self.rpc.call("fundrawtransaction", [raw, options], uid)
        except RPCError as error:
            if error.code in (-4, -6):
                raise WalletError("Core could not cover the amount and network fee with the available inputs.") from error
            raise
        decoded = self.rpc.call("decoderawtransaction", [funded["hex"]])
        inputs = [(v["txid"], v["vout"]) for v in decoded["vin"]]
        if any(i not in coins for i in inputs):
            raise WalletError("The spendable inputs changed. Review the payment again.")
        total_in = sum(coins[i][0] for i in inputs)
        outputs = decoded["vout"]
        payment = [v for v in outputs if v["n"] != funded["changepos"]]
        if len(payment) != 1 or payment[0]["scriptPubKey"].get("address") != address or sat(payment[0]["value"]) != n:
            raise WalletError("Core returned an unexpected recipient or amount.")
        own = 0
        for v in outputs:
            owned = self.rpc.call("getaddressinfo", [v["scriptPubKey"]["address"]], uid)["ismine"]
            if v["n"] == funded["changepos"] and not owned:
                raise WalletError("Core could not verify the change address.")
            if owned:
                own += sat(v["value"])
        fee = total_in - sum(sat(v["value"]) for v in outputs)
        if fee < 0 or fee != sat(funded["fee"]):
            raise WalletError("Core could not verify the network fee.")
        review = dict(id=uuid.uuid4().hex, network=self.net, wallet=uid, address=address, amount=n,
                      fee=fee, remaining=balance - total_in + own)
        self.draft = (review, funded["hex"], coins, inputs)
        return review

    def confirm(self, uid, draft_id, password):
        if not self.draft:
            raise WalletError("Review the payment again.")
        review, raw, coins, inputs = self.draft
        if review["id"] != draft_id or uid != review["wallet"] or self.selected() != uid:
            raise WalletError("The selected wallet or payment changed. Review it again.")
        profile, current = self.spend_context(uid)
        if coins != current:
            self.draft = None
            raise WalletError("The spendable balance changed. Review the payment again.")
        if profile["commitment"]:
            with self.signer.open(profile["encrypted"], password) as key:
                if key.commitment() != profile["commitment"]:
                    raise WalletError("The encrypted key does not match this wallet.")
                signed = key.sign(raw, [coins[i] for i in inputs])
        else:
            self.rpc.call("walletpassphrase", [password, 30], uid)
            try:
                signed_tx = self.rpc.call("signrawtransactionwithwallet", [raw], uid)
                if not signed_tx["complete"]:
                    raise WalletError("Core could not sign all the payment inputs.")
                signed = signed_tx["hex"]
            finally:
                self.rpc.call("walletlock", wallet=uid)
        _, latest = self.spend_context(uid)
        if latest != coins:
            self.draft = None
            raise WalletError("The spendable balance changed. Review the payment again.")
        check, = self.rpc.call("testmempoolaccept", [[signed]])
        if not check["allowed"] or sat(check["fees"]["base"]) != review["fee"]:
            self.draft = None
            raise WalletError("The node cannot accept the reviewed payment. Review it again.")
        txid = check["txid"]
        with self.store.db:
            self.store.db.execute("INSERT INTO payments VALUES(?,?,?,?)", (self.net, uid, txid, signed))
        self.draft = None
        try:
            self.retry(uid)
        except (OSError, RPCError, http.client.HTTPException):
            pass  # The signed bytes are already durable. Retry by txid.
        return {"txid": txid, "pending": bool(self.pending(uid))}
