# PyInstaller uses one bytecode archive for both slices of the executable.
from pathlib import Path
import platform
import sys
import tempfile

from PyInstaller.archive.readers import CArchiveReader
from PyInstaller.utils.hooks import collect_data_files

sys.path.insert(0, SPECPATH)
from package import ARCHES, BUILD, HERE, output, run, universal

peer = BUILD / "core-source/contrib/peer"
analysis = Analysis(
    [str(HERE / "service/main.py")],
    pathex=[str(HERE / "service"), str(peer)],
    hiddenimports=["peer"],
    datas=collect_data_files("certifi") + [(str(peer / name), ".") for name in ("cloudflare-v4.txt", "cloudflare-v6.txt")],
)

other_arch = next(arch for arch in ARCHES if arch != platform.machine())
other_env = BUILD / ("runtime-" + other_arch)
environments = (
    (Path(sys.prefix).resolve(), other_env),
    (Path(sys.base_prefix).resolve(), (other_env / "bin/python").resolve().parents[1]),
)
binaries = []
for name, source, kind in analysis.binaries:
    if kind == "SYMLINK" or set(output("lipo", "-archs", source).split()) == set(ARCHES):
        binaries.append((name, source, kind))
        continue
    original = Path(source).resolve()
    for current, other in environments:
        if original.is_relative_to(current):
            counterpart = other / original.relative_to(current)
            break
    else:
        raise ValueError(f"Cannot locate the {other_arch} build of {name}.")
    merged = BUILD / "service-libraries" / name
    merged.parent.mkdir(parents=True, exist_ok=True)
    universal([original, counterpart], merged)
    binaries.append((name, str(merged), kind))

exe = EXE(
    PYZ(analysis.pure), analysis.scripts, binaries, analysis.datas, [],
    name="WalletService", target_arch="universal2", console=True, upx=False,
)

# Check the signed native files that will actually be unpacked at startup.
archive = CArchiveReader(exe.name)
with tempfile.TemporaryDirectory(dir=BUILD) as temp:
    for name, entry in archive.toc.items():
        if entry[-1] != "b":
            continue
        binary = Path(temp) / Path(name).name
        binary.write_bytes(archive.extract(name))
        if set(output("lipo", "-archs", binary).split()) != set(ARCHES):
            raise ValueError(f"Missing architecture in the packaged {name}.")
        run("codesign", "--verify", "--strict", "--all-architectures", binary)
