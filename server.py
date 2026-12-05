"""QBIT Wallet static frontend and a narrow API for native watch-only descriptor wallets."""
import base64
import hashlib
import http.client
import json
import mimetypes
import os
import re
import threading
import time
from collections import deque
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent / "dist"
GENESIS = {
    "main": "00000000640d0c82c305402d11e5018add66a264e038d72f295e08e4049a2f7d",
    "chernobyl": "000000003df68208bf350ff2c6ac634afc908138b28a1b730f8193a2e4f5bc50",
}
LOCKS = {network: threading.Lock() for network in GENESIS}
RECENT = {network: deque() for network in GENESIS}
MAX_WALLETS = int(os.environ.get("QBIT_MAX_WATCH_WALLETS", "256"))
ROUTE = re.compile(r"/api/v1/(main|chernobyl)/wallets(?:/([a-f0-9]{64}))?")
SATOSHIS = Decimal(100_000_000)


class RPCError(Exception):
    def __init__(self, code):
        self.code = code


class PublicError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def rpc(net, method, params=(), name=None):
    prefix = "QBIT_" + net.upper() + "_RPC_"
    auth = (os.environ[prefix+"USER"] + ":" + os.environ[prefix+"PASSWORD"]).encode()
    conn = http.client.HTTPConnection(os.environ[prefix+"HOST"], int(os.environ[prefix+"PORT"]), timeout=60)
    try:
        conn.request("POST", "/wallet/"+name if name else "/",
                     json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}),
                     {"Authorization": "Basic " + base64.b64encode(auth).decode(), "Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status in (401, 403):
            raise RPCError(None)
        reply = json.loads(response.read(), parse_float=Decimal)
        if reply.get("error"):
            raise RPCError(reply["error"].get("code"))
        return reply["result"]
    finally:
        conn.close()


def registered(net):
    return {w["name"] for w in rpc(net, "listwalletdir")["wallets"] if w["name"].startswith("web-")}


def provision(net, name, client):
    names = registered(net)
    if name in names:
        try:
            rpc(net, "loadwallet", {"filename": name, "load_on_startup": True})
        except RPCError as exc:
            if exc.code != -35:
                raise
        return
    recent = RECENT[net]
    now = time.monotonic()
    while recent and now - recent[0][0] > 3600:
        recent.popleft()
    if len(recent) >= 60 or sum(who == client for _, who in recent) >= 8:
        raise PublicError(429, "Wallet creation limit reached. Try again later.")
    if len(names) >= MAX_WALLETS:
        raise PublicError(503, "Wallet capacity reached. Existing wallets remain available.")
    rpc(net, "createwallet", {"wallet_name": name, "disable_private_keys": True, "blank": True,
                              "descriptors": True, "load_on_startup": True})
    recent.append((now, client))


def wallet(net, key, create, client):
    name = "web-" + key
    if rpc(net, "getblockhash", [0]) != GENESIS[net]:
        raise RPCError(None)
    lock = LOCKS[net]
    if not lock.acquire(timeout=5):
        raise PublicError(503, "The wallet service is busy. Try again.")
    try:
        try:
            info = rpc(net, "getwalletinfo", name=name)
        except RPCError as exc:
            if exc.code != -18:
                raise
            if not create:
                raise PublicError(404, "Unknown wallet.")
            provision(net, name, client)
            info = rpc(net, "getwalletinfo", name=name)
        if info["private_keys_enabled"] or not info["descriptors"]:
            raise RPCError(None)
        descriptor = rpc(net, "getdescriptorinfo", ["mldsa87("+key+")"])["descriptor"]
        address, = rpc(net, "deriveaddresses", [descriptor])
        if not rpc(net, "getaddressinfo", [address], name)["ismine"]:
            if not create:
                raise PublicError(409, "Register the public key to finish importing this wallet.")
            result, = rpc(net, "importdescriptors", [[{"desc": descriptor, "timestamp": 0}]], name)
            if not result.get("success") or not rpc(net, "getaddressinfo", [address], name)["ismine"]:
                raise RPCError(None)
        balances = rpc(net, "getbalances", name=name)
    finally:
        lock.release()
    amounts = balances["mine"]
    return {"network": net, "address": address, "watch_only": True,
            "confirmed_sat": int(amounts["trusted"] * SATOSHIS),
            "pending_sat": int(amounts["untrusted_pending"] * SATOSHIS),
            "immature_sat": int(amounts["immature"] * SATOSHIS),
            "height": balances["lastprocessedblock"]["height"]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # Requests contain public wallet identifiers.

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def send(self, status, data, mime):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; connect-src 'self'; "
                         "img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; font-src 'self'; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def json(self, code, obj):
        self.send(code, json.dumps(obj).encode(), "application/json; charset=utf-8")

    def dispatch(self):
        path = urlsplit(self.path).path
        route = ROUTE.fullmatch(path)
        if route:
            net, key = route.groups()
            creating = self.command == "POST"
            if (creating and key) or (not creating and not key):
                raise PublicError(405, "Unsupported method for this resource.")
            if creating:
                if self.headers.get("Origin") and urlsplit(self.headers["Origin"]).netloc != self.headers.get("Host"):
                    raise PublicError(403, "Use the wallet on its own origin.")
                size = int(self.headers.get("Content-Length", "0"))
                if not 1 <= size <= 256 or self.headers.get_content_type() != "application/json":
                    raise PublicError(400, "Send a JSON public key commitment.")
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict) or set(body) != {"commitment"} or not isinstance(body["commitment"], str) or not re.fullmatch("[a-f0-9]{64}", body["commitment"]):
                    raise PublicError(400, "Send the SHA-256 commitment of the ML-DSA-87 public key.")
                key = body["commitment"]
            client = hashlib.sha256((self.headers.get("X-Real-IP") or self.client_address[0]).encode()).digest()
            self.json(200, wallet(net, key, creating, client))
            return
        if self.command == "POST":
            raise PublicError(404, "Unknown endpoint.")
        if path == "/healthz":
            self.json(200, {"status": "ok"})
            return
        relative = "index.html" if path == "/" else path.lstrip("/")
        file = (ROOT / relative).resolve()
        if not file.is_relative_to(ROOT) or not file.is_file():
            raise PublicError(404, "File not found.")
        self.send(200, file.read_bytes(), mimetypes.guess_type(file.name)[0] or "application/octet-stream")

    def do_GET(self):
        try:
            self.dispatch()
        except PublicError as exc:
            self.json(exc.status, {"error": exc.message})
        except (ValueError, UnicodeError):
            self.json(400, {"error": "Invalid request."})
        except (RPCError, KeyError, OSError, http.client.HTTPException):
            self.json(503, {"error": "Qbitcoin Core is temporarily unavailable."})

    do_HEAD = do_POST = do_GET


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
