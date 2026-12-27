#!/usr/bin/env python3
"""Download the same integrity-locked public Linux diagnostic NDK used by FFmpeg 8 CI."""
import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tarfile

from port import TOOLS, sha

recipe = TOOLS / "ffmpeg8/ci-prepare-inputs.py"
spec = importlib.util.spec_from_file_location("legacy_ci_inputs", recipe)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def prepare(output):
    if output.exists():
        raise ValueError("new NDK output required")
    output.mkdir(parents=True)
    tool = json.loads((TOOLS / "ffmpeg8/producer-inputs.lock.json").read_text())["toolchain"]
    archive = output / "toolchain.tar.gz"
    subprocess.run(["curl", "-fLsS", "--retry", "2", "--max-time", "900",
                    tool["url"], "-o", str(archive)], check=True)
    if sha(archive) != tool["sha256"]:
        raise ValueError("diagnostic toolchain archive digest mismatch")
    with tarfile.open(archive) as tar:
        matches = [m for m in tar.getmembers() if m.name.endswith(".zip") and "/native-linux-x64-" in m.name]
        if len(matches) != 1:
            raise ValueError("native target zip must be unique")
        with (output / "native.zip").open("wb") as f:
            shutil.copyfileobj(tar.extractfile(matches[0]), f)
    module.extract_native_zip(output / "native.zip", output / "ndk-unpacked")
    natives = list((output / "ndk-unpacked").rglob("llvm/bin/clang"))
    if len(natives) != 1:
        raise ValueError("could not uniquely identify native NDK")
    ndk = natives[0].parents[2]
    ndk.rename(output / "ndk")
    compiler = output / "ndk/llvm/bin/aarch64-unknown-linux-ohos-clang"
    subprocess.run([str(compiler), "--version"], check=True)
    probe = output / "probe.c"
    probe.write_text("int main(void) { return 0; }\n")
    subprocess.run([str(compiler), str(probe), "-o", str(output / "probe")], check=True)
    (output / "toolchain.json").write_text(json.dumps(tool, indent=2) + "\n")
    # Reclaim two archives after successful, verified extraction.
    archive.unlink()
    (output / "native.zip").unlink()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    prepare(parser.parse_args().output.resolve())
