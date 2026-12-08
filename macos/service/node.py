"""Own the private Core instance and the upstream Qbitcoin peer bridge."""
import asyncio
import base64
import contextlib
from dataclasses import dataclass
from decimal import Decimal
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
from urllib.parse import quote


@dataclass(frozen=True)
class Chain:
    name: str
    directory: str
    genesis: str
    magic: str
    legacy: tuple
    reserve: str


CHAINS = {
    "main": Chain("main", "main-ponw-v2", "0000072e42966adef84443a521477bfa0113e1c6329d1248aef34836b37d7d10",
                  "36b75eef", ("95a29d51", "c9ab2dbb"), "2d59339586cb4fb8b9dda08a6da66d718d0d8ca86a5f1708c9f0b37bba301bff"),
    "aden": Chain("aden", "aden-ponw-v2", "0001480589d1675d1b28aca2f2e5e624d2b322f1609b177476ae1fae0794c0d6",
                  "ca648ab7", ("8a016449", "07a2cd10", "e01be1a2"), "1f097b15d6af4a23284e60493ece10402d0c17b5dc14a2753b20994ba1bc26c2"),
}


class WalletError(Exception):
    """An English error suitable for the interface."""


def connection_status(chain, peers):
    if not any(peer.get("version", 0) > 0 for peer in peers):
        return "Connecting"
    # Both public chains already have a block-one reserve. Core can briefly report
    # zero headers and no initial download just after the first peer handshake.
    awaiting_first_block = chain["chain"] in CHAINS and chain["blocks"] == 0
    if awaiting_first_block or chain["initialblockdownload"] or chain["blocks"] != chain["headers"]:
        return "Syncing"
    return "Ready"


class RPCError(Exception):
    def __init__(self, code, method):
        self.code, self.method = code, method
        super().__init__(f"Core could not complete {method} ({code}).")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class RPC:
    def __init__(self, port, cookie, chain):
        self.port, self.cookie, self.chain = port, cookie, chain

    def call(self, method, args=(), wallet=None, timeout=30):
        # Read the rotating cookie from the app's own data directory on every connection.
        auth = base64.b64encode(self.cookie.read_bytes().strip()).decode()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            path = "/" if wallet is None else "/wallet/" + quote(wallet, safe="")
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": args})
            conn.request("POST", path, body, {"Content-Type": "application/json", "Authorization": "Basic " + auth})
            response = conn.getresponse()
            if response.status in (401, 403):
                raise ConnectionError("Local Core authentication is unavailable.")
            data = json.loads(response.read(), parse_float=Decimal)
            if data.get("error"):
                raise RPCError(data["error"]["code"], method)
            return data["result"]
        finally:
            conn.close()

    def verify(self):
        if self.call("getblockhash", [0], timeout=3) != self.chain.genesis:
            raise WalletError("The local node has a different genesis block.")


class Peer:
    def __init__(self, chain, port):
        from peer import run
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="Qbitcoin peer", daemon=True)
        self.thread.start()
        self.future = asyncio.run_coroutine_threadsafe(run(chain, port), self.loop)

    def close(self):
        async def finish():
            children = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
            for task in children:
                task.cancel()
            await asyncio.gather(*children, return_exceptions=True)
        asyncio.run_coroutine_threadsafe(finish(), self.loop).result(timeout=8)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join()
        self.loop.close()


class Node:
    def __init__(self, directory, binary, chain):
        self.directory, self.binary, self.chain = Path(directory), binary, chain
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.walletdir = self.directory / "wallets"
        self.walletdir.mkdir(mode=0o700, exist_ok=True)
        ports_file = self.directory / "ports.json"
        if ports_file.exists():
            self.port, self.bridge_port = json.loads(ports_file.read_text())
        else:
            self.port, self.bridge_port = free_port(), free_port()
            while self.port == self.bridge_port:
                self.bridge_port = free_port()
            tmp = ports_file.with_suffix(".new")
            tmp.write_text(json.dumps([self.port, self.bridge_port]))
            os.replace(tmp, ports_file)
        self.rpc = RPC(self.port, self.directory / chain.directory / ".cookie", chain)
        self.process = self.peer = None
        self.adopted = False
        self.next_start = self.next_connect = 0

    def maintain(self):
        now = time.monotonic()
        if self.peer and self.peer.future.done():
            self.peer.close()
            self.peer = None
        if not self.peer:
            self.peer = Peer(self.chain.name, self.bridge_port)
        if self.process and self.process.poll() is not None:
            self.process = None
        if not self.process and now >= self.next_start:
            self.next_start = now + 5
            try:
                self.rpc.verify()
                self.adopted = True
            except (OSError, RPCError, ValueError, http.client.HTTPException):
                self.adopted = False
                self.process = subprocess.Popen([
                    self.binary, "-chain=" + self.chain.name, "-datadir=" + str(self.directory),
                    "-rpcbind=127.0.0.1", "-rpcallowip=127.0.0.1", f"-rpcport={self.port}",
                    "-listen=0", "-listenonion=0", "-dnsseed=0", "-fixedseeds=0", "-discover=0",
                    "-printtoconsole=0", "-fallbackfee=0.00001000", "-prune=0", "-deprecatedrpc=encryptwallet",
                    "-walletdir=" + str(self.walletdir),
                    f"-addnode=127.0.0.1:{self.bridge_port}"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if now >= self.next_connect:
            self.next_connect = now + 12
            with contextlib.suppress(OSError, RPCError, ValueError, http.client.HTTPException):
                self.rpc.verify()
                if not self.rpc.call("getconnectioncount"):
                    self.rpc.call("addnode", [f"127.0.0.1:{self.bridge_port}", "onetry"])

    def close(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            self.process.wait()
        elif self.adopted:
            self.rpc.verify()
            self.rpc.call("stop", timeout=5)
        if self.peer:
            self.peer.close()
            self.peer = None
