"""Start the unmodified application from a DMG in a disposable user home."""
import argparse
import ctypes
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "service"))
from node import CHAINS, RPC, RPCError
from store import Store


def verify_native_processes(app_pid, node_pid, arch):
    proc = ctypes.CDLL("/usr/lib/libproc.dylib")
    cpu_type = {"arm64": 0x0100000c, "x86_64": 0x01000007}[arch]
    pid = node_pid
    names = set()
    while pid > 1:
        info = (ctypes.c_int32 * 2)()
        # Darwin PROC_PIDARCHINFO reports the running slice, including under Rosetta.
        if proc.proc_pidinfo(pid, 19, 0, info, ctypes.sizeof(info)) != ctypes.sizeof(info) or info[0] != cpu_type:
            raise RuntimeError(f"Process {pid} did not launch as {arch}.")
        name = ctypes.create_string_buffer(1024)
        if not proc.proc_name(pid, name, len(name)):
            raise RuntimeError(f"Could not identify process {pid}.")
        names.add(name.value.decode())
        if pid == app_pid:
            break
        pid = int(subprocess.check_output(["ps", "-o", "ppid=", "-p", str(pid)]))
    if pid != app_pid or not {"QbitcoinWallet", "WalletService", "qbitd"} <= names:
        raise RuntimeError("Core is not running under the installed app and its wallet service.")


def connected(profile, child, chain, previous_pid=None):
    network = profile / chain.name
    tip_dir = network / chain.directory
    for _ in range(240):
        if child.poll() is not None:
            raise RuntimeError("The installed wallet closed during startup.")
        try:
            pid = int((tip_dir / "qbitd.pid").read_text())
            if pid != previous_pid:
                port, _ = json.loads((network / "ports.json").read_text())
                rpc = RPC(port, tip_dir / ".cookie", chain)
                rpc.verify()
                info = rpc.call("getblockchaininfo")
                peers = rpc.call("getpeerinfo")
                if (info["chain"] == chain.name and not info["initialblockdownload"] and 0 < info["blocks"] == info["headers"]
                        and any(p.get("version", 0) > 0 for p in peers)):
                    return rpc, pid, info["blocks"]
        except (OSError, ValueError, RPCError, http.client.HTTPException):
            pass
        time.sleep(.5)
    raise TimeoutError("The installed app did not reach the network tip.")


def launch(arch, app, home, chain):
    home.mkdir(exist_ok=True)
    profile = home / "Library/Application Support/Qbitcoin Wallet"
    env = dict(os.environ, HOME=str(home), CFFIXED_USER_HOME=str(home))
    child = subprocess.Popen([app / "Contents/MacOS/QbitcoinWallet"], env=env)
    try:
        rpc, pid, _ = connected(profile, child, chain)
        verify_native_processes(child.pid, pid, arch)
        first_block = rpc.call("getblock", [rpc.call("getblockhash", [1]), 2])
        assert any(out["scriptPubKey"]["hex"] == "5220" + chain.reserve and out["value"] == 1_050_000
                   for out in first_block["tx"][0]["vout"])
        # This RPC cookie and this daemon exist only in the newly created test home.
        rpc.call("stop")
        _, new_pid, height = connected(profile, child, chain, previous_pid=pid)
        verify_native_processes(child.pid, new_pid, arch)
        quit_app = """import AppKit
        let pid = Int32(CommandLine.arguments.last!)!
        guard NSRunningApplication(processIdentifier: pid)?.terminate() == true else { exit(1) }
        """
        subprocess.run(["xcrun", "swift", "-e", quit_app, str(child.pid)], check=True, timeout=30)
        if child.wait(timeout=35) or list(profile.glob("*/*/.cookie")):
            raise RuntimeError("Quit did not close the installed app and its node.")
        print(f"{arch} installed application, {chain.name} reserve and reconnect at block {height}, clean quit PASS", flush=True)
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    native = "arm64" if subprocess.check_output(["sysctl", "-in", "hw.optional.arm64"]).strip() == b"1" else "x86_64"
    parser.add_argument("arch", nargs="?", default=native, choices=["arm64", "x86_64"],
                        help="Expected architecture of the Mac running the installed app test.")
    parser.add_argument("--dmg", type=Path, default=HERE / "dist/Qbitcoin-Wallet-macOS-universal.dmg")
    args = parser.parse_args()
    if args.arch != native:
        parser.error(f"This Mac runs the installed app as {native}. Run the {args.arch} native check on that hardware.")
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        mount = root / "mount"
        mount.mkdir()
        subprocess.run(["hdiutil", "attach", "-quiet", "-readonly", "-nobrowse", "-mountpoint", mount, args.dmg], check=True)
        try:
            app = root / "Applications/Qbitcoin Wallet.app"
            app.parent.mkdir()
            subprocess.run(["ditto", mount / app.name, app], check=True)
        finally:
            subprocess.run(["hdiutil", "detach", "-quiet", mount], check=True)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", "--all-architectures", app], check=True)
        home = root / "Home"
        launch(args.arch, app, home, CHAINS["main"])
        store = Store(home / "Library/Application Support/Qbitcoin Wallet")
        store.set_pref("network", "aden")
        store.db.close()
        launch(args.arch, app, home, CHAINS["aden"])
