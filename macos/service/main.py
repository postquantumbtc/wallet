"""Private, line-delimited IPC for the signed app's local web view."""
import argparse
import contextlib
import fcntl
import http.client
import json
import os
from pathlib import Path
import queue
import re
import signal
import sys
import threading
import time

import certifi

from keys import Signer, private_key_text, read_key_file
from node import CHAINS, Node, RPCError, WalletError
from store import Store
from wallet import Wallet


class Session:
    def __init__(self, store, signer, contents):
        self.store, self.signer, self.contents = store, signer, contents
        self.node = None
        self.switch(store.pref("network", "main"))

    def switch(self, network):
        if network not in CHAINS:
            raise WalletError("Choose Mainnet or Aden testnet.")
        if self.node:
            self.node.close()
        self.node = Node(self.store.root / network, self.contents / "Helpers/qbitd", CHAINS[network])
        self.wallet = Wallet(self.store, self.signer, self.node.rpc, self.node.walletdir)
        self.store.set_pref("network", network)

    def dispatch(self, action, p):
        wallet = self.wallet
        if action == "state":
            return wallet.state(p.get("count", 20), p.get("skip", 0))
        if p.get("network") != wallet.net:
            raise WalletError("The network changed. Open the wallet again.")
        if action == "network":
            self.switch(p["target"])
        elif action == "select":
            wallet.select(p["id"])
        elif action == "fixed":
            if not re.fullmatch(r"[0-9a-f]{64}", p["seed"]):
                raise WalletError("The recovery words are invalid.")
            wallet.fixed(p["name"], p["password"], bytes.fromhex(p["seed"]))
        elif action == "privateKey":
            data = private_key_text(p["keyText"]) if "keyText" in p else read_key_file(p["path"])
            wallet.import_private_key(p["name"], p["password"], data, p["filePassword"])
        elif action == "restore":
            wallet.restore(p["name"], p["path"], p["password"])
        elif action == "swap":
            wallet.swap(p["address"])
        else:
            uid = p.get("wallet")
            if not uid or uid != wallet.selected():
                raise WalletError("The selected wallet changed. Open it again.")
            if action == "rename":
                wallet.rename(uid, p["name"])
            elif action == "backup":
                wallet.backup(uid, p["path"])
            elif action == "prepare":
                return wallet.prepare(uid, p["address"], p["amount"], p["saved"])
            elif action == "confirm":
                return wallet.confirm(uid, p["draft"], p["password"])
            elif action == "cancel":
                wallet.draft = None
            else:
                raise WalletError("Unknown wallet action.")
        return True

def run(root, contents):
    os.umask(0o077)
    store = Store(root)
    lock = (root / "session.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    signer = Signer(contents / "Frameworks/WalletSigner.dylib")
    os.environ["SSL_CERT_FILE"] = certifi.where()
    # The upstream peer module prints connection diagnostics. Reserve stdout for IPC.
    replies, sys.stdout = sys.stdout, sys.stderr
    inbox = queue.Queue()

    def read_input():
        for line in sys.stdin.buffer:
            inbox.put(line)
        inbox.put(None)

    threading.Thread(target=read_input, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: inbox.put(None))
    session = Session(store, signer, contents)
    next_tick = 0
    try:
        while True:
            if time.monotonic() >= next_tick:
                with contextlib.suppress(OSError, RPCError, WalletError, http.client.HTTPException):
                    session.node.maintain()
                    session.wallet.reconcile()
                next_tick = time.monotonic() + 3
            try:
                line = inbox.get(timeout=1)
            except queue.Empty:
                continue
            if line is None:
                break
            request_id = None
            try:
                if len(line) > 100_000:
                    raise WalletError("The request is too large.")
                msg = json.loads(line)
                request_id = msg["id"]
                result = session.dispatch(msg["action"], msg["params"])
                reply = {"id": request_id, "result": result}
            except WalletError as exc:
                reply = {"id": request_id, "error": str(exc)}
            except RPCError as exc:
                message = {-6: "Insufficient funds for the amount and network fee.",
                           -14: "The wallet password is incorrect.",
                           -28: "Core is starting. Try again shortly."}.get(exc.code, str(exc))
                reply = {"id": request_id, "error": message}
            except (OSError, http.client.HTTPException):
                reply = {"id": request_id, "error": "The local node or selected file is unavailable. Try again."}
            except Exception:
                reply = {"id": request_id, "error": "Could not complete the wallet action. Check the selected wallet and file."}
            replies.write(json.dumps(reply) + "\n")
            replies.flush()
    finally:
        try:
            session.node.close()
        finally:
            store.db.close()
            lock.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("contents", type=Path)
    args = parser.parse_args()
    run(args.directory, args.contents)
