#!/usr/bin/env python3
"""Create a candidate FFmpeg 9.1 OHOS source tree from a fixed upstream Git commit.

No source or evidence in the FFmpeg 8 pipeline is edited.  The imported
Phase28/30 changes are applied with exact contexts; unexpected drift fails.
"""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent
LOCK = json.loads((HERE / "sources.lock.json").read_text())
LEGACY = TOOLS / "ffmpeg8/phase30-close-recovery"
OVERLAY = TOOLS / "phase30-consumer-handoff/ffmpeg-input/source/libavcodec"
SKIP_FILES = {
    "libavcodec/ohdec.c",  # recover the exact Phase30 revision, not Phase28
    "libavcodec/bsf/hevc_mp4toannexb.c",  # rewritten upstream; explicitly port SEI precedence
    "libavformat/libsmbclient.c",  # current ARM64 producer is no-Samba
}
SKIP_HUNKS = {
    ("configure", "@@ -3425,7 +3425,7 @@"),
    ("libavcodec/Makefile", "@@ -17,6 +17,7 @@"),
    ("libavcodec/Makefile", "@@ -432,7 +433,7 @@"),
    ("libavcodec/allcodecs.c", "@@ -863,6 +863,7 @@"),
    ("libavcodec/codec_desc.c", "@@ -3494,6 +3494,13 @@"),
    ("libavcodec/codec_id.h", "@@ -556,6 +556,7 @@"),
    ("libavcodec/parsers.c", "@@ -29,6 +29,7 @@"),
    ("libavformat/Makefile", "@@ -144,6 +145,7 @@"),
}


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as src:
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def check_sha(path, expected):
    if sha(path) != expected:
        raise ValueError(f"source fingerprint mismatch: {path}")


def checked_path(root, rel):
    if Path(rel).is_absolute() or ".." in Path(rel).parts:
        raise ValueError(f"unsafe path {rel}")
    p = root / rel
    if not p.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"source path escapes: {rel}")
    return p


def replace(path, before, after):
    text = path.read_text()
    if text.count(before) != 1:
        raise ValueError(f"expected exactly one source context: {path}: {before[:100]}")
    path.write_text(text.replace(before, after, 1))


def patch_files(text):
    """Parse this repository's unified diff with no fuzzy matching."""
    files = []
    current = None
    hunk = None
    for line in text.splitlines():
        if line.startswith("--- "):
            current = {"old": line[4:], "hunks": []}
            files.append(current)
            hunk = None
        elif line.startswith("+++ "):
            if current is None or not line.startswith("+++ b/"):
                raise ValueError(f"unexpected file marker {line}")
            current["path"] = line[6:]
        elif line.startswith("@@ "):
            if current is None or not re.match(r"^@@ -[0-9]+(?:,[0-9]+)? \+[0-9]+(?:,[0-9]+)? @@", line):
                raise ValueError(f"unexpected hunk {line}")
            hunk = {"header": line, "lines": []}
            current["hunks"].append(hunk)
        elif hunk is not None and line[:1] in (" ", "+", "-"):
            hunk["lines"].append(line)
        elif line.startswith("\\ No newline"):
            raise ValueError("unexpected missing newline in locked patch")
        elif line and not line.startswith("diff --git"):
            raise ValueError(f"unexpected patch line {line[:100]}")
    return files


def historical_patch(source):
    original = TOOLS / "phase28/source/ffmpeg.patch"
    check_sha(original, LOCK["legacy"]["phase28PatchSHA256"])
    skipped = set()
    skipped_files = set()
    for entry in patch_files(original.read_text()):
        name = entry["path"]
        if name in SKIP_FILES:
            skipped_files.add(name)
            continue
        path = checked_path(source, name)
        if entry["old"] == "/dev/null":
            if path.exists():
                raise ValueError(f"new overlay conflicts with upstream: {name}")
            if len(entry["hunks"]) != 1 or any(not l.startswith("+") for l in entry["hunks"][0]["lines"]):
                raise ValueError(f"invalid new-file patch: {name}")
            path.write_text("\n".join(l[1:] for l in entry["hunks"][0]["lines"]) + "\n")
            continue
        if entry["old"] != f"a/{name}":
            raise ValueError(f"unexpected patch path {entry['old']}")
        for hunk in entry["hunks"]:
            key = (name, hunk["header"])
            if key in SKIP_HUNKS:
                skipped.add(key)
                continue
            before = "\n".join(l[1:] for l in hunk["lines"] if not l.startswith("+"))
            after = "\n".join(l[1:] for l in hunk["lines"] if not l.startswith("-"))
            replace(path, before, after)
    if skipped != SKIP_HUNKS or skipped_files != SKIP_FILES:
        raise ValueError("historical patch shape changed")


def recover_ohdec(source):
    # Keep the real, accepted callback/token lifetime architecture; upstream
    # 9.1's dec_ref RefStruct is not equivalent to the detached shell and
    # Surface quarantine. Only API adaptation below is new/unverified.
    check_sha(OVERLAY / "ohdec.c", LOCK["legacy"]["phase30BaselineSHA256"])
    check_sha(OVERLAY / "ohcodec_diagnostic.h", LOCK["legacy"]["phase30DiagnosticHeaderSHA256"])
    check_sha(LEGACY / "recover.patch", LOCK["legacy"]["recoverPatchSHA256"])
    for filename in ("ohdec.c", "ohcodec_diagnostic.h"):
        shutil.copyfile(OVERLAY / filename, source / "libavcodec" / filename)
    subprocess.run(["patch", "--batch", "--fuzz=0", "-p1", "-i", str(LEGACY / "recover.patch")],
                   cwd=source, check=True)
    check_sha(source / "libavcodec/ohdec.c", LOCK["legacy"]["phase30RecoveredSHA256"])
    shutil.copyfile(LEGACY / "no-smb-abi.c", source / "libavformat/ohcodec_smb_abi.c")


def apply_port(source):
    historical_patch(source)
    recover_ohdec(source)
    for operation in json.loads((HERE / "manual-edits.json").read_text()):
        replace(checked_path(source, operation["path"]), operation["before"], operation["after"])
    # Bind the exact previously built OHCodec implementation before the EOS fix.
    check_sha(source / "libavcodec/ohdec.c", LOCK["eosDrain"]["preFixOHDecSHA256"])
    for operation in json.loads((HERE / LOCK["eosDrain"]["editFile"]).read_text()):
        replace(checked_path(source, operation["path"]), operation["before"], operation["after"])
    check_sha(source / "libavcodec/ohdec.c", LOCK["cooperativeReceive"]["preFixOHDecSHA256"])
    for operation in json.loads((HERE / LOCK["cooperativeReceive"]["editFile"]).read_text()):
        replace(checked_path(source, operation["path"]), operation["before"], operation["after"])
    check_sha(source / "libavcodec/ohdec.c", LOCK["perfEof"]["preFixOHDecSHA256"])
    for operation in json.loads((HERE / LOCK["perfEof"]["editFile"]).read_text()):
        replace(checked_path(source, operation["path"]), operation["before"], operation["after"])
    # The TLS pin is a separately scoped port; check the exact pre-edit upstream
    # files, then apply only the locked contexts. No change to other TLS backends.
    tls_pin = LOCK["tlsPeerPin"]
    for rel, expected in tls_pin["preFixGitBlobs"].items():
        path = checked_path(source, rel)
        actual = subprocess.check_output(["git", "hash-object", str(path)], text=True).strip()
        if actual != expected:
            raise ValueError(f"TLS pin pre-fix Git blob differs: {rel}")
    for operation in json.loads((HERE / tls_pin["editFile"]).read_text()):
        if operation["path"] not in tls_pin["preFixGitBlobs"]:
            raise ValueError("TLS pin edit escapes exact source scope")
        replace(checked_path(source, operation["path"]), operation["before"], operation["after"])
    scope = LOCK["httpsIgnoreScope"]
    for operation in json.loads((HERE / scope["editFile"]).read_text()):
        if operation["path"] not in tls_pin["preFixGitBlobs"]:
            raise ValueError("HTTPS ignore edit escapes exact source scope")
        replace(checked_path(source, operation["path"]), operation["before"], operation["after"])
    for library, version in LOCK["abi"].items():
        defs = (source / library / "version.h").read_text()
        major = source / library / "version_major.h"
        if major.is_file():
            defs += major.read_text()
        for part, expected in zip(("MAJOR", "MINOR", "MICRO"), version):
            if not re.search(rf"^#define {library.upper()}_VERSION_{part}\s+{expected}\s*$", defs, re.M):
                raise ValueError(f"{library} ABI does not match lock: {part}")
    if not (source / "libavcodec/bsf/dovi_split.c").is_file():
        raise ValueError("FFmpeg 9.1 P7 bitstream splitter is missing")


def checkout(repo, output):
    if output.exists():
        raise ValueError("use a new source output")
    commit = LOCK["upstream"]["commit"]
    resolved = subprocess.check_output(["git", "-C", str(repo), "rev-parse", f"{commit}^{{commit}}"], text=True).strip()
    if resolved != commit:
        raise ValueError("upstream commit is unavailable")
    output.mkdir(parents=True)
    with subprocess.Popen(["git", "-C", str(repo), "archive", commit], stdout=subprocess.PIPE) as git:
        with tarfile.open(fileobj=git.stdout, mode="r|") as tar:
            tar.extractall(output, filter="data")
        if git.wait():
            raise ValueError("git archive failed")
    apply_port(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg-git", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    checkout(args.ffmpeg_git.resolve(), args.output.resolve())
    print(args.output.resolve())
