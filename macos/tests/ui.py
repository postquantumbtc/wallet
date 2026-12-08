"""Run creation, QR decoding, network switching and restart in the packaged WKWebView."""
import argparse
import fcntl
import os
from pathlib import Path
import plistlib
import subprocess
import tempfile

HERE = Path(__file__).resolve().parents[1]


def smoke(arch, source, temp, screenshot):
    bundle = temp / "Wallet UI Test.app"
    subprocess.run(["ditto", source, bundle], check=True)
    info = bundle / "Contents/Info.plist"
    metadata = plistlib.loads(info.read_bytes())
    metadata.update(CFBundleIdentifier=f"org.postquantumbtc.wallet.uitests.{arch.replace('_', '-')}",
                    CFBundleName="Wallet UI Test", CFBundleDisplayName="Wallet UI Test")
    info.write_bytes(plistlib.dumps(metadata))
    exe = bundle / "Contents/MacOS/QbitcoinWallet"
    subprocess.run(["xcrun", "swiftc", "-parse-as-library", "-swift-version", "5", "-D", "WALLET_UI_TEST",
                    "-target", f"{arch}-apple-macos15.0", HERE / "Host.swift", HERE / "tests/UITest.swift", "-o", exe], check=True)
    subprocess.run(["codesign", "--force", "--sign", "-", bundle], check=True)
    for step in ("create", "reopen"):
        marker = temp / (step + ".txt")
        env = dict(os.environ, QBIT_TEST_DIRECTORY=str(temp / "profile"), QBIT_TEST_STEP=step, QBIT_TEST_RESULT=str(marker))
        if screenshot:
            env["QBIT_TEST_SCREENSHOT"] = str(screenshot)
        subprocess.run(["arch", "-" + arch, exe], env=env, check=True, timeout=330)
        result = marker.read_text()
        if result != "PASS":
            raise RuntimeError(result)
        profile = temp / "profile"
        with (profile / "session.lock").open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if list(profile.glob("*/*/.cookie")):
            raise RuntimeError("A bundled Core process did not shut down cleanly.")
        print(arch, step, result, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("arch", choices=["arm64", "x86_64"])
    parser.add_argument("--app", type=Path, default=HERE / "dist/Qbitcoin Wallet.app")
    parser.add_argument("--screenshot", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        smoke(args.arch, args.app, Path(folder), args.screenshot)
