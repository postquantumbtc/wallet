"""Exercise the actual wallet engine with disposable keys and two loopback-only peers."""
import argparse
from dataclasses import replace
from decimal import Decimal
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest import TestCase, mock

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "service"))
from keys import Signer
from main import Session
from node import CHAINS, RPC, RPCError, WalletError, connection_status, free_port
from store import Store
from wallet import Wallet

check = TestCase()
VECTOR = bytes(range(32))
COMMIT = "91dc389cfaa01470b7f66eee45a4ae9026d154817c754dfe22298b3fa241ffcd"


class LocalNode:
    def __init__(self, binary, path):
        path.mkdir()
        self.port, rpcport = free_port(), free_port()
        self.walletdir = path / "wallets"
        self.walletdir.mkdir()
        self.proc = subprocess.Popen([
            binary, "-regtest", "-datadir=" + str(path), f"-rpcport={rpcport}", f"-bind=127.0.0.1:{self.port}",
            "-walletdir=" + str(self.walletdir), "-discover=0", "-dnsseed=0", "-fixedseeds=0", "-natpmp=0",
            "-listenonion=0", "-connect=0", "-keypool=5", "-fallbackfee=0.00001000", "-deprecatedrpc=encryptwallet",
            "-printtoconsole=0"], stdout=subprocess.DEVNULL)
        self.rpc = RPC(rpcport, path / "regtest/.cookie", CHAINS["main"])
        for _ in range(160):
            try:
                genesis = self.rpc.call("getblockhash", [0])
                break
            except (OSError, RPCError):
                if self.proc.poll() is not None:
                    raise RuntimeError("Use a Core build configured with BUILD_TESTS=ON.")
                time.sleep(.1)
        self.rpc.chain = replace(CHAINS["main"], name="regtest", genesis=genesis, magic="58765d8f", reserve=COMMIT)

    def stop(self):
        self.proc.terminate()
        self.proc.wait(30)


def keys_test(signer, openssl):
    with signer.open(VECTOR) as key:
        assert key.commitment() == COMMIT
        envelope = key.encrypt("fixture")
    with check.assertRaises(WalletError):
        signer.open(envelope, "wrong")
    with signer.open(VECTOR.hex().upper().encode() + b"\n") as key:
        assert key.commitment() == COMMIT
    samples = []
    for fmt in ("PEM", "DER"):
        for variant in ("seed-only", "seed-priv", "priv-only"):
            data = subprocess.check_output([openssl, "pkey", "-inform", "DER", "-passin", "pass:fixture",
                                            "-outform", fmt, "-provparam", "ml-dsa.output_formats=" + variant], input=envelope)
            with signer.open(data) as key:
                assert key.commitment() == COMMIT
            samples.append(data)
    # OpenSSL's priv-only PKCS#8 fixture ends with the FIPS 204 private-key OCTET STRING.
    assert samples[-1][-4900:-4896] == bytes.fromhex("04821320")
    expanded = samples[-1][-4896:]
    for data in (expanded, expanded.hex().upper().encode()):
        with signer.open(data) as key:
            assert key.commitment() == COMMIT
    with check.assertRaises(WalletError):
        signer.open(bytes(4896))
    encrypted_pem = subprocess.check_output([openssl, "pkcs8", "-topk8", "-scrypt", "-passout", "pass:fixture",
                                             "-inform", "DER"], input=samples[-1])
    with signer.open(encrypted_pem, "fixture") as key:
        assert key.commitment() == COMMIT
    return encrypted_pem  # Expanded-only, with no recoverable seed.


def private_key_recovery(root, node, signer, recipient, encrypted_pem):
    store = Store(root / "private-key-profile")
    local = SimpleNamespace(rpc=node.rpc, walletdir=node.walletdir, close=lambda: None)
    with mock.patch("main.Node", return_value=local):
        session = Session(store, signer, root)
    seed = VECTOR[::-1]
    with signer.open(seed) as key:
        commitment = key.commitment()
        encrypted = key.encrypt("source password")
    assert commitment != node.rpc.chain.reserve
    key_file = root / "ordinary.key"
    key_file.write_bytes(encrypted)
    params = dict(network="regtest", name="Imported key", password="local password", filePassword="source password")
    for text in ("a" * 32, "-----BEGIN PRIVATE KEY-----12345", "xyz" * 22):
        with check.assertRaises(WalletError):
            session.dispatch("privateKey", dict(params, keyText=text))
    with check.assertRaises(WalletError):
        session.dispatch("privateKey", dict(params, path=key_file, filePassword="wrong"))
    wallet = session.wallet
    assert not wallet.selected()
    session.dispatch("privateKey", dict(params, path=key_file))
    uid = wallet.selected()
    profile = store.profile("regtest", uid)
    assert profile["kind"] == "key" and profile["commitment"] == commitment
    with check.assertRaises(WalletError):
        signer.open(profile["encrypted"], "source password")
    with check.assertRaisesRegex(WalletError, "already on this network"):
        session.dispatch("privateKey", dict(params, keyText=seed.hex().upper()))
    address = wallet.state()["address"]
    assert node.rpc.call("validateaddress", [address])["witness_program"] == commitment
    node.rpc.call("generatetoaddress", [101, address])
    draft = wallet.prepare(uid, recipient, "1")
    sent = wallet.confirm(uid, draft["id"], "local password")
    tx = node.rpc.call("getrawtransaction", [sent["txid"], True])
    assert {v["scriptPubKey"]["address"] for v in tx["vout"]} == {address, recipient}
    backup = root / "ordinary-backup.pem"
    wallet.backup(uid, backup)
    session.dispatch("privateKey", dict(params, name="Pasted PEM", keyText=encrypted_pem.decode("ascii"), filePassword="fixture"))
    assert store.profile("regtest", wallet.selected())["commitment"] == COMMIT
    store.db.close()

    restored_store = Store(root / "private-key-backup")
    restored = Wallet(restored_store, signer, node.rpc, node.walletdir)
    restored.restore("Restored key", backup, "local password")
    assert restored_store.profile("regtest", restored.selected())["kind"] == "key"
    assert restored.state()["address"] == address
    restored_store.db.close()


def exercise(args, root, node, peer):
    rpc = node.rpc
    for public_network in CHAINS:
        genesis_only = dict(chain=public_network, blocks=0, headers=0, initialblockdownload=False)
        assert connection_status(genesis_only, [{"version": 70016}]) == "Syncing"
    with check.assertRaisesRegex(WalletError, "different genesis"):
        RPC(rpc.port, rpc.cookie, CHAINS["main"]).verify()
    rpc.call("addnode", [f"127.0.0.1:{peer.port}", "onetry"])
    rpc.call("createwallet", ["recipient"])
    recipient = rpc.call("getnewaddress", wallet="recipient")
    signer = Signer(args.signer)
    reserve_file = keys_test(signer, args.openssl)
    store = Store(root / "store")
    wallet = Wallet(store, signer, rpc, node.walletdir)
    bad = replace(rpc.chain, reserve="11" * 32)
    with mock.patch.object(wallet, "chain", bad), check.assertRaises(WalletError):
        wallet.fixed("Wrong reserve", "fixture", reserve_file, "fixture", kind="reserve")
    wallet.fixed("Test reserve", "fixture", reserve_file, "fixture", kind="reserve")
    uid = wallet.selected()
    state = wallet.state()
    own = state["address"]
    assert own and rpc.call("validateaddress", [own])["witness_program"] == COMMIT
    wallet.rename(uid, "Test reserve renamed")
    rpc.call("generatetoaddress", [100, own])
    assert wallet.state()["balance"]["spendable"] == 0
    rpc.call("generatetoaddress", [1, own])
    state = wallet.state()
    assert state["status"] == "Ready" and state["balance"]["spendable"] == 50 * 10**8, state
    coin = rpc.call("listunspent", [1], uid)[0]
    outpoint = [{"txid": coin["txid"], "vout": coin["vout"]}]
    rpc.call("lockunspent", [False, outpoint], uid)
    assert wallet.state()["balance"]["spendable"] == 0
    rpc.call("lockunspent", [True, outpoint], uid)
    wallet.swap(recipient)
    with check.assertRaises(WalletError):
        wallet.swap("aden1zj8wr38865q28pdlkdmhytf9wjqndz4yp0365ml3z9x9nlgjpllxs30r2r9")
    with check.assertRaises(WalletError):
        wallet.prepare(uid, recipient, "NaN")
    with check.assertRaises(WalletError):
        wallet.prepare(uid, recipient, "50")
    review = wallet.prepare(uid, "", "2", saved=True)
    assert review["fee"] == 1945 and review["remaining"] == 4_800_000_000 - 1945
    with check.assertRaises(WalletError):
        wallet.confirm(uid, review["id"], "wrong")
    assert not rpc.call("getrawmempool")
    # Drive the same cancel and network-change commands as the WKWebView.
    # Both chains use the two disposable local regtest daemons.
    def local_node(directory, binary, chain):
        local = node if chain.name == "main" else peer
        return SimpleNamespace(rpc=local.rpc, walletdir=local.walletdir, close=lambda: None)
    with mock.patch("main.Node", side_effect=local_node):
        session = Session(store, signer, root)
        ctx = {"network": "regtest", "wallet": uid}
        params = dict(ctx, address=recipient, amount="2", saved=False)
        draft = session.dispatch("prepare", params)
        session.dispatch("cancel", ctx)
        with check.assertRaisesRegex(WalletError, "Review"):
            session.dispatch("confirm", dict(ctx, draft=draft["id"], password="fixture"))
        draft = session.dispatch("prepare", params)
        session.dispatch("network", dict(ctx, target="aden"))
        session.dispatch("network", dict(ctx, target="main"))
        with check.assertRaisesRegex(WalletError, "Review"):
            session.dispatch("confirm", dict(ctx, draft=draft["id"], password="fixture"))
        assert not rpc.call("getrawmempool")
    review = wallet.prepare(uid, recipient, "2")
    rpc.call("generatetoaddress", [1, own])
    with check.assertRaisesRegex(WalletError, "balance changed"):
        wallet.confirm(uid, review["id"], "fixture")
    review = wallet.prepare(uid, "", "2", saved=True)
    real_call = rpc.call
    def lose_ack(method, *params, **kwargs):
        result = real_call(method, *params, **kwargs)
        if method == "sendrawtransaction":
            raise ConnectionError("Simulated lost acknowledgement")
        return result
    with mock.patch.object(rpc, "call", side_effect=lose_ack):
        sent = wallet.confirm(uid, review["id"], "fixture")
    assert sent["pending"] and len(rpc.call("getrawmempool")) == 1
    store.db.close()
    store = Store(root / "store")
    wallet = Wallet(store, signer, rpc, node.walletdir)
    assert wallet.selected() == uid and wallet.state()["profiles"][0]["name"] == "Test reserve renamed"
    wallet.fixed("Different selected wallet", "fixture", bytes(32))
    assert wallet.selected() != uid
    wallet.reconcile()
    assert not wallet.pending(uid) and len(rpc.call("getrawmempool")) == 1
    wallet.select(uid)
    tx = rpc.call("getrawtransaction", [sent["txid"], True])
    assert {v["scriptPubKey"]["address"] for v in tx["vout"]} == {recipient, own}
    assert rpc.call("getmempoolentry", [sent["txid"]])["fees"]["base"] == Decimal("0.00001945")
    rpc.call("generatetoaddress", [1, recipient])
    balance = wallet.state()["balance"]["spendable"]
    review = wallet.prepare(uid, own, "1")
    assert review["remaining"] == balance - review["fee"]
    wallet.confirm(uid, review["id"], "fixture")
    rpc.call("generatetoaddress", [1, recipient])
    ordinary = wallet.prepare(uid, recipient, "0.25")
    attempts = []
    def interrupt_first_send(method, *params, **kwargs):
        if method == "sendrawtransaction":
            attempts.append(params[0][0])
            if len(attempts) == 1:
                raise ConnectionError("Simulated disconnect before delivery")
        return real_call(method, *params, **kwargs)
    with mock.patch.object(rpc, "call", side_effect=interrupt_first_send):
        sent_ordinary = wallet.confirm(uid, ordinary["id"], "fixture")
        assert sent_ordinary["pending"] and sent_ordinary["txid"] not in rpc.call("getrawmempool")
        wallet.retry(uid)
    assert len(attempts) == 2 and attempts[0] == attempts[1] and not wallet.pending(uid)
    assert rpc.call("getmempoolentry", [sent_ordinary["txid"]])["fees"]["base"] * 10**8 == ordinary["fee"]
    rpc.call("generatetoaddress", [1, recipient])
    wallet.swap("")
    assert not wallet.state()["swap"]
    key_file = root / "fixed-backup.pem"
    wallet.backup(uid, key_file)
    restored_store = Store(root / "fresh-profile")
    recovered = Wallet(restored_store, signer, rpc, node.walletdir)
    with check.assertRaises(WalletError):
        recovered.restore("Wrong password", key_file, "wrong")
    with mock.patch.object(recovered, "chain", CHAINS["aden"]), check.assertRaisesRegex(WalletError, "different network"):
        recovered.restore("Wrong network", key_file, "fixture")
    recovered.restore("Fixed key backup", key_file, "fixture")
    assert recovered.state()["address"] == own
    assert recovered.state()["balance"]["spendable"] == wallet.state()["balance"]["spendable"]
    restored_store.db.close()
    words_store = Store(root / "recovery-words")
    from_words = Wallet(words_store, signer, rpc, node.walletdir)
    from_words.fixed("Recovered from original entropy", "new password", VECTOR)
    assert from_words.state()["address"] == own
    assert from_words.state()["balance"]["spendable"] == wallet.state()["balance"]["spendable"]
    words_store.db.close()
    first_page, second_page = wallet.state(2), wallet.state(2, 2)
    assert first_page["hasOlderHistory"] and len(second_page["history"]) == 2
    assert wallet.state(4)["history"] == first_page["history"] + second_page["history"]

    # A native Core backup must preserve the private internal change branch as well.
    change = rpc.call("getrawchangeaddress", wallet="recipient")
    rpc.call("generatetoaddress", [101, change])
    core_file = root / "source.dat"
    rpc.call("backupwallet", [str(core_file)], "recipient")
    wallet.restore_core("Native", core_file, "native fixture")
    native = wallet.selected()
    assert rpc.call("getaddressinfo", [change], native)["ismine"]
    native_review = wallet.prepare(native, own, "0.5")
    wallet.confirm(native, native_review["id"], "native fixture")
    rpc.call("generatetoaddress", [1, recipient])
    native_backup = root / "native-backup.dat"
    wallet.backup(native, native_backup)
    with check.assertRaises(RPCError):
        wallet.restore_core("Incorrect password", native_backup, "wrong")
    wallet.restore_core("Second native", native_backup, "native fixture")
    assert rpc.call("getaddressinfo", [change], wallet.selected())["ismine"]

    # A receiving-only native descriptor needs change returned to an owned address.
    rpc.call("createwallet", {"wallet_name": "external", "blank": True, "passphrase": "external fixture"})
    rpc.call("walletpassphrase", ["external fixture", 60], "external")
    desc = "mldsa87(priv:" + bytes([73] * 32).hex() + "/*)"
    checksum = rpc.call("getdescriptorinfo", [desc])["checksum"]
    imported, = rpc.call("importdescriptors", [[{"desc": desc + "#" + checksum, "timestamp": 0,
                                                 "active": True, "range": [0, 8]}]], "external")
    assert imported["success"], imported
    external = rpc.call("getnewaddress", wallet="external")
    rpc.call("generatetoaddress", [101, external])
    external_backup = root / "external.dat"
    rpc.call("backupwallet", [str(external_backup)], "external")
    wallet.restore("Receiving only", external_backup, "external fixture")
    external_uid = wallet.selected()
    review = wallet.prepare(external_uid, recipient, "1")
    paid = wallet.confirm(external_uid, review["id"], "external fixture")
    tx = rpc.call("getrawtransaction", [paid["txid"], True])
    assert {v["scriptPubKey"]["address"] for v in tx["vout"]} == {recipient, wallet.state()["address"]}

    # Model a recognized earlier chain with the same public scripts.
    with sqlite3.connect(native_backup) as db:
        db.execute("PRAGMA application_id=" + str(int.from_bytes(bytes.fromhex("95a29d51"), "big", signed=True)))
    wallet.restore_core("Earlier network", native_backup, "native fixture")
    assert rpc.call("getaddressinfo", [change], wallet.selected())["ismine"]
    assert wallet.state()["balance"]["spendable"] > 0
    with sqlite3.connect(native_backup) as db:
        db.execute("PRAGMA application_id=123")
    with check.assertRaisesRegex(WalletError, "different"):
        wallet.restore_core("Other network", native_backup, "fixture")
    watch = root / "watch.dat"
    rpc.call("backupwallet", [str(watch)], uid)
    wallet.restore_core("Watch only", watch, "")
    assert wallet.state()["balance"]["spendable"] == 0
    with check.assertRaisesRegex(WalletError, "watch only"):
        wallet.prepare(wallet.selected(), recipient, "1")
    empty = root / "empty-watch.dat"
    rpc.call("createwallet", {"wallet_name": "empty-watch", "blank": True, "disable_private_keys": True})
    rpc.call("backupwallet", [str(empty)], "empty-watch")
    wallet.restore("Empty watch wallet", empty, "")
    assert wallet.state()["address"] is None and wallet.state()["balance"]["spendable"] == 0
    store.db.close()
    private_key_recovery(root, node, signer, recipient, reserve_file)
    print("PASS: ordinary private-key import, password encryption, signed payment, fixed change and backup recovery.")
    print("PASS: ML-DSA key formats, reserve identity, maturity, 1945-sat fee, change, cancellation, balance changes,")
    print("      network changes, lost acknowledgement, restart, normal/swap/self payments, native and legacy backups, watch-only recovery.")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--qbitd", type=Path, required=True)
    p.add_argument("--signer", type=Path, required=True)
    p.add_argument("--openssl", default="openssl")
    args = p.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        node = LocalNode(args.qbitd, root / "node")
        try:
            peer = LocalNode(args.qbitd, root / "peer")
            try:
                exercise(args, root, node, peer)
            finally:
                peer.stop()
        finally:
            node.stop()
