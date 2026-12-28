#!/usr/bin/env python3
"""Validate an immutable candidate SDK before any MPV or app consumption."""
import argparse
import json
from pathlib import Path

from build import SDK_ID, LIBRARIES, audit_elf, audit_pkgconfig, inventory, check, audit_cooperative_codec, audit_tls_peer_pin
from port import LOCK, check_sha



def verify(sdk, manifest_sha256, ndk, producer_commit=None):
    manifest = sdk / "manifest.json"
    check_sha(manifest, manifest_sha256)
    meta = json.loads(manifest.read_text())
    check(meta["id"] == SDK_ID and meta["schemaVersion"] == 1, "wrong SDK schema/id")
    check(meta["producer"] == "ohos_ijkplayer" and meta["targetAbi"] == "arm64-v8a", "wrong SDK producer or ABI")
    if producer_commit is not None:
        check(meta["producerCommit"] == producer_commit, "SDK producer commit differs from pinned input")
    check(meta["source"]["ffmpegCommit"] == LOCK["upstream"]["commit"] and
          meta["source"]["version"] == LOCK["upstream"]["version"] and meta["abi"] == LOCK["abi"],
          "wrong FFmpeg source or ABI")
    check(meta["source"]["tlsPeerPin"] == LOCK["tlsPeerPin"], "TLS peer pin source contract differs")
    check(meta["formalArtifactAllowed"] is False and meta["targetRuntimeVerified"] is False
          and meta["diagnosticInjection"] is False, "candidate status changed unexpectedly")
    check(not any(p.is_symlink() for p in sdk.rglob("*")), "candidate SDK contains a symlink")
    actual = [row for row in inventory(sdk) if row["path"] != "manifest.json"]
    check(meta["files"] == actual, "candidate files differ from immutable manifest")
    libraries = [row for row in actual if row["path"] in {f"lib/{name}" for name in LIBRARIES}]
    physical = {p.name for p in (sdk / "lib").iterdir()
                if any(p.name.startswith(f"{library}.so") for library in LOCK["abi"])}
    check(physical == LIBRARIES, "foreign FFmpeg ABI or development alias in candidate")
    check(meta["libraries"] == libraries and len(libraries) == len(LIBRARIES),
          "candidate six-library binding is incomplete")
    audit_pkgconfig(sdk)
    audit_cooperative_codec(sdk)
    audit_tls_peer_pin(sdk)
    if ndk is not None:
        check(audit_elf(ndk, sdk) == json.loads((sdk / "evidence/ELF-REPORT.json").read_text()),
              "candidate ELF evidence differs")
    print("verified", manifest_sha256,
          "(file inventory; ELF re-audited)" if ndk else "(file inventory only)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", required=True, type=Path)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--ndk", type=Path)
    parser.add_argument("--producer-commit")
    args = parser.parse_args()
    verify(args.sdk.resolve(), args.manifest_sha256, args.ndk.resolve() if args.ndk else None, args.producer_commit)
