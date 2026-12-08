"""Build the universal, self-contained Qbitcoin Wallet app and drag-install image."""
import argparse
import hashlib
import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD = HERE / "build"
DIST = HERE / "dist"
CORE = "043bb2f97b7fd1d1b7f39f9cd1a67f0d7804eecc"
SSL = "openssl-3.6.5"
SSL_SHA = "a2157c2830efdec3788939b00c9b0638306d3f0bbb76dc4832ee503bb397df98"
ARCHES = ("arm64", "x86_64")
DMG = "Qbitcoin-Wallet-macOS-universal.dmg"


def run(*args, cwd=None):
    subprocess.run([str(arg) for arg in args], cwd=cwd, check=True)


def output(*args):
    return subprocess.check_output(list(map(str, args)), text=True).strip()


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sources(repo):
    source = BUILD / "core-source"
    # Always materialize the pinned tree, independent of the working checkout.
    if not (source / ".wallet-revision").exists() or (source / ".wallet-revision").read_text() != CORE:
        source.mkdir(exist_ok=True)
        with tempfile.TemporaryFile() as archive:
            subprocess.run(["git", "-C", repo, "archive", CORE], stdout=archive, check=True)
            archive.seek(0)
            with tarfile.open(fileobj=archive) as tar:
                tar.extractall(source, filter="data")
        (source / ".wallet-revision").write_text(CORE)
    archive = BUILD / (SSL + ".tar.gz")
    if not archive.exists() or sha(archive) != SSL_SHA:
        with tempfile.NamedTemporaryFile(dir=BUILD) as tmp:
            url = f"https://github.com/openssl/openssl/releases/download/{SSL}/{archive.name}"
            with urllib.request.urlopen(url, timeout=120) as response:
                shutil.copyfileobj(response, tmp)
            tmp.flush()
            if sha(Path(tmp.name)) != SSL_SHA:
                raise ValueError("OpenSSL source checksum mismatch.")
            shutil.copyfile(tmp.name, archive)
    if not (BUILD / SSL / "Configure").exists():
        with tarfile.open(archive) as tar:
            tar.extractall(BUILD, filter="data")
    return source


def build_arch(arch, source, jobs):
    core = BUILD / ("core-" + arch)
    sdk = Path(output("xcrun", "--sdk", "macosx", "--show-sdk-path"))
    # CMake needs sqlite's include directory without shadowing the SDK's other headers.
    sqlite = BUILD / "sqlite-headers"
    sqlite.mkdir(exist_ok=True)
    for header in ("sqlite3.h", "sqlite3ext.h"):
        shutil.copyfile(sdk / "usr/include" / header, sqlite / header)
    run("cmake", "-G", "Ninja", "-S", source, "-B", core, "-DCMAKE_SYSTEM_NAME=Darwin",
        "-DCMAKE_SYSTEM_PROCESSOR=" + arch, "-DCMAKE_OSX_ARCHITECTURES=" + arch, "-DCMAKE_OSX_DEPLOYMENT_TARGET=15.0",
        "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_CXX_FLAGS_RELEASE=-O2", "-DBUILD_TESTS=OFF", "-DBUILD_GUI=OFF",
        "-DWITH_ZMQ=OFF", "-DENABLE_IPC=OFF", "-DENABLE_WALLET=ON", "-DCLIENT_VERSION_IS_RELEASE=ON",
        "-DCMAKE_PREFIX_PATH=" + output("brew", "--prefix", "boost"), "-DSQLite3_INCLUDE_DIR=" + str(sqlite),
        "-DSQLite3_LIBRARY=" + str(sdk / "usr/lib/libsqlite3.tbd"))
    run("cmake", "--build", core, "--parallel", jobs, "--target", "qbitd")
    ssl = BUILD / ("ssl-intel" if arch == "x86_64" else "ssl-arm64")
    ssl.mkdir(exist_ok=True)
    if not (ssl / "Makefile").exists():
        run(BUILD / SSL / "Configure", f"darwin64-{arch}-cc", "no-shared", "no-tests", "no-module",
            "-mmacosx-version-min=15.0", cwd=ssl)
    run("make", "-j" + str(jobs), "build_libs", cwd=ssl)
    run("xcrun", "clang++", "-std=c++23", "-O2", "-arch", arch, "-mmacosx-version-min=15.0",
        "-dynamiclib", "-Wl,-dead_strip", "-Wl,-install_name,@rpath/WalletSigner.dylib",
        "-I" + str(source / "src"), "-I" + str(core / "src"), "-I" + str(ssl / "include"),
        "-I" + str(BUILD / SSL / "include"), HERE / "Signer.cpp",
        *[core / "lib" / ("libbitcoin_" + part + ".a") for part in ("consensus", "common", "util", "crypto")],
        core / "src/secp256k1/lib/libsecp256k1.a", ssl / "libcrypto.a", "-o", BUILD / f"signer-{arch}.dylib")
    run("xcrun", "swiftc", "-swift-version", "5", "-parse-as-library", "-O", "-target", f"{arch}-apple-macos15.0",
        HERE / "Host.swift", "-o", BUILD / ("host-" + arch))

    platform = "aarch64" if arch == "arm64" else arch
    release = "cpython-3.12.15-macos-" + platform + "-none"
    run("uv", "python", "install", release)
    env = BUILD / ("runtime-" + arch)
    if not env.exists():
        run("uv", "venv", "--python", output("uv", "python", "find", release), env)
    python = env / "bin/python"
    run("uv", "pip", "install", "--python", python, "pyinstaller==6.22.3", "websockets==15.0.1", "certifi==2026.11.20")


def freeze_service():
    python = BUILD / ("runtime-" + platform.machine()) / "bin/python"
    run(python, "-m", "PyInstaller", "--noconfirm", "--distpath", BUILD / "services",
        "--workpath", BUILD / "freeze-universal2", HERE / "WalletService.spec")


def universal(inputs, target):
    run("lipo", "-create", *inputs, "-output", target)
    if set(output("lipo", "-archs", target).split()) != set(ARCHES):
        raise ValueError("Missing architecture in " + target.name)
    run("codesign", "--force", "--sign", "-", "--timestamp=none", target)


def assemble(source, destination):
    bundle = destination / "Qbitcoin Wallet.app"
    contents = bundle / "Contents"
    helpers, resources = contents / "Helpers", contents / "Resources"
    web = resources / "Web"
    for directory in (helpers, contents / "MacOS", contents / "Frameworks", web):
        directory.mkdir(parents=True, exist_ok=True)
    universal([BUILD / ("host-" + arch) for arch in ARCHES], contents / "MacOS/QbitcoinWallet")
    universal([BUILD / ("core-" + arch) / "bin/qbitd" for arch in ARCHES], helpers / "qbitd")
    universal([BUILD / f"signer-{arch}.dylib" for arch in ARCHES], contents / "Frameworks/WalletSigner.dylib")
    service = helpers / "WalletService"
    shutil.copy2(BUILD / "services" / service.name, service)
    if set(output("lipo", "-archs", service).split()) != set(ARCHES):
        raise ValueError("The wallet service must support both Mac architectures.")
    run("codesign", "--verify", "--strict", "--all-architectures", service)
    (contents / "Info.plist").write_bytes(plistlib.dumps(dict(
        CFBundleExecutable="QbitcoinWallet", CFBundleIdentifier="org.postquantumbtc.wallet",
        CFBundleDisplayName="Qbitcoin Wallet", CFBundleName="Qbitcoin Wallet", CFBundlePackageType="APPL",
        CFBundleVersion="3", CFBundleShortVersionString="1.2.0", CFBundleDevelopmentRegion="en", CFBundleLocalizations=["en"],
        CFBundleIconFile="Wallet.icns", LSMinimumSystemVersion="15.0", LSRequiresNativeExecution=True, NSHighResolutionCapable=True)))
    shutil.copyfile(HERE / "index.html", web / "index.html")
    shutil.copyfile(ROOT / "public/theme.css", web / "theme.css")
    shutil.copytree(ROOT / "public/fonts", web / "fonts", dirs_exist_ok=True)
    (web / "brand").mkdir(exist_ok=True)
    shutil.copyfile(ROOT / "public/brand/qbit-logo.svg", web / "brand/qbit-logo.svg")
    run(ROOT / "node_modules/.bin/esbuild", ROOT / "src/desktop/Desktop.tsx", "--bundle", "--format=iife",
        "--platform=browser", "--target=safari18", "--minify", '--define:process.env.NODE_ENV="production"',
        "--outfile=" + str(web / "desktop.js"))
    licenses = resources / "Licenses"
    licenses.mkdir(exist_ok=True)
    for origin, name in ((source / "COPYING", "Core"), (source / "src/crypto/mldsa-native/LICENSE", "ML-DSA"),
                         (source / "src/secp256k1/COPYING", "secp256k1"), (BUILD / SSL / "LICENSE.txt", "OpenSSL")):
        shutil.copyfile(origin, licenses / (name + ".txt"))
    for project in ("leveldb", "crc32c", "minisketch"):
        shutil.copyfile(source / "src" / project / "LICENSE", licenses / (project + ".txt"))
    for project in ("react", "react-dom", "scheduler", "lucide-react", "@noble/hashes", "@noble/curves",
                    "@noble/post-quantum", "@scure/base", "@scure/bip39"):
        shutil.copyfile(ROOT / "node_modules" / project / "LICENSE", licenses / (project.replace("/", "-") + ".txt"))
    env = BUILD / ("runtime-" + platform.machine())
    packages = env / "lib/python3.12/site-packages"
    for project in ("websockets", "certifi", "pyinstaller"):
        for license_file in packages.glob(project + "-*.dist-info/licenses/*"):
            if license_file.is_file():
                shutil.copyfile(license_file, licenses / (project + "-" + license_file.name))
    pylicense = Path(output(env / "bin/python", "-c", "import sysconfig;print(sysconfig.get_path('stdlib'))")) / "LICENSE.txt"
    shutil.copyfile(pylicense, licenses / "Python.txt")
    with tempfile.TemporaryDirectory(dir=BUILD) as temp:
        icons = Path(temp) / "Wallet.iconset"
        icons.mkdir()
        for size in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                filename = f"icon_{size}x{size}" + ("@2x" if scale == 2 else "") + ".png"
                run("sips", "-z", size * scale, size * scale, ROOT / "public/brand/qbit-icon.png", "--out", icons / filename)
        run("iconutil", "-c", "icns", icons, "-o", resources / "Wallet.icns")
    shutil.copyfile(HERE / "README.md", resources / "Wallet Guide.md")
    run("codesign", "--force", "--sign", "-", "--timestamp=none", bundle)
    run("codesign", "--verify", "--deep", "--strict", "--all-architectures", bundle)
    return bundle


def image(bundle, destination):
    with tempfile.TemporaryDirectory(dir=destination) as temp:
        stage = Path(temp) / "image"
        stage.mkdir()
        run("ditto", bundle, stage / bundle.name)
        (stage / "Applications").symlink_to("/Applications")
        dmg = Path(temp) / DMG
        run("hdiutil", "create", "-quiet", "-format", "UDZO", "-fs", "HFS+", "-volname", "Qbitcoin Wallet", "-srcfolder", stage, dmg)
        run("codesign", "--sign", "-", "--timestamp=none", dmg)
        run("codesign", "--verify", "--strict", dmg)
        run("hdiutil", "verify", "-quiet", dmg)
        mount = Path(temp) / "mount"
        mount.mkdir()
        run("hdiutil", "attach", "-quiet", "-readonly", "-nobrowse", "-mountpoint", mount, dmg)
        try:
            run("codesign", "--verify", "--deep", "--strict", "--all-architectures", mount / bundle.name)
        finally:
            run("hdiutil", "detach", "-quiet", mount)
        os.replace(dmg, destination / DMG)
    (destination / "SHA256SUMS").write_text(sha(destination / DMG) + "  " + DMG + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core", type=Path, default=ROOT.parent / "qbitcoin")
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--output", type=Path, default=DIST, help="Directory for the app, DMG and checksum.")
    args = parser.parse_args()
    BUILD.mkdir(exist_ok=True)
    destination = args.output.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    src = sources(args.core)
    for target_arch in ARCHES:
        build_arch(target_arch, src, args.jobs)
    freeze_service()
    with tempfile.TemporaryDirectory(dir=destination) as temp:
        staging = Path(temp)
        app = assemble(src, staging)
        image(app, destination)
        target = destination / app.name
        previous = staging / "previous.app"
        if target.exists():
            target.rename(previous)
        try:
            app.rename(target)
        except OSError:
            if previous.exists():
                previous.rename(target)
            raise
