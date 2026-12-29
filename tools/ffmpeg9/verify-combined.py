#!/usr/bin/env python3
"""Strict verification of the combined diagnostic candidate, never formal release."""
import argparse
import json
from pathlib import Path

from combined import EIGHT, PLAN, ARCHIVES, runtime_elf, audit_mpv_pc, audit_host_recovery_header, audit_hw_output_header, audit_dv_output_header
from build import audit_elf, audit_pkgconfig, check, inventory, audit_cooperative_codec, audit_tls_peer_pin_contract
from port import check_sha, LOCK


def verify(root, pinned, producer, ndk):
    manifest = root / "manifest.json"
    check_sha(manifest, pinned)
    meta = json.loads(manifest.read_text())
    check(meta["schemaVersion"] == 1 and meta["producer"] == "ohos_ijkplayer" and
          meta["producerCommit"] == producer and meta["targetAbi"] == "arm64-v8a", "identity differs")
    check(meta["id"] == PLAN["output"]["id"] and meta["abi"] == LOCK["abi"], "wrong combined artifact ABI")
    check(meta["source"]["ffmpegCommit"] == LOCK["upstream"]["commit"] and
          meta["source"]["mpvCommit"] == PLAN["mpv"]["commit"] and
          meta["source"]["libplaceboCommit"] == PLAN["libplacebo"]["commit"] and
          meta["source"]["patchCommit"] == PLAN["patchRepo"]["commit"], "source binding differs")
    audit_tls_peer_pin_contract(meta["source"])
    check(meta["formalArtifactAllowed"] is False and meta["targetRuntimeVerified"] is False and
          meta["diagnosticInjection"] is False and meta["historicalToolchainIdentityProven"] is False,
          "candidate status differs")
    check(not any(x.is_symlink() for x in root.rglob("*")), "untrusted symlink")
    files = [row for row in inventory(root) if row["path"] != "manifest.json"]
    check(files == meta["files"], "file digest mismatch")
    libs = [row for row in files if row["path"] in {f"lib/{name}" for name in EIGHT}]
    check(libs == meta["libraries"] and len(libs) == 8, "incomplete eight-library runtime")
    physical = {p.name for p in (root / "lib").iterdir() if p.is_file() and ".so" in p.name}
    check(physical == EIGHT, "unexpected other runtime library")
    packaged_lock = json.loads((root / "evidence/combined-sources.lock.json").read_text())
    check(packaged_lock["source"] == PLAN, "packaged source lock differs")
    source_binding = json.loads((root / "evidence/source-binding.json").read_text())
    check(source_binding["lock"] == PLAN, "actual source binding differs")
    patch_inventory = [{k: row[k] for k in ("path", "gitBlob", "size", "target")} for row in source_binding["patches"]]
    check(patch_inventory == PLAN["patchRepo"]["patches"] and len(patch_inventory) == 18,
          "actual ordered source patch inventory differs")
    packed = [row for row in patch_inventory if "chroma-interleave" in row["path"]]
    check(len(packed) == 1 and packed[0] == patch_inventory[-2] and
          packed[0]["path"].endswith("/mpv-v0.42.0-fel-chroma-interleave.patch"),
          "unexpected packed chroma candidate source placement")
    check(patch_inventory[-1]["path"].endswith("/mpv-v0.42.0-current-dv-output-snapshot.patch"),
          "current DV output snapshot source missing")
    audit_pkgconfig(root)
    audit_cooperative_codec(root)
    mpv = (root / 'lib/libmpv.so').read_bytes()
    for marker in (b'OHCodec asynchronous retry scheduler enabled', b'OHCodec cooperative retry disabled (no confirmed P7 BL/EL pair)', b'OHCodec ordinary receive synchronous; cooperative EOF scheduler enabled', b'vidall-perf-observation', b'VIDALL_PERF_V1 stage=decoder-avframe', b'VIDALL_PERF_V1 stage=decoder-delivery', b'VIDALL_PERF_V1 stage=vo-drop-before-draw', b'VIDALL_PERF_V1 stage=gpu-valid-submit', b'VIDALL_PERF_V2 stage=vo-draw-segments', b'VIDALL_PERF_V2 stage=lp-vulkan', b'VIDALL_PERF_V2 stage=lp-cache', b'VIDALL_PERF_V2 stage=lp-gpu-samples', b'VIDALL_PERF_V3 stage=software-el-upload', b'scope=vo-lifetime gpu_upload_completion=unavailable', b'pool_released_handles=', b'pool_storage_estimate_bytes=', b'packed_frames=', b'packed_source_chroma_planes=', b'packed_uploads=', b'packed_preupload_fallbacks=', b'packed_upload_failures=', b'packed_copy_bytes=', b'packed_filter_precision_fallbacks=', b'packed_layout_fallbacks=', b'packed_scratch_fallbacks=', b'packed_copy_calls=', b'packed_copy_total_ns=', b'packed_copy_max_ns=', b'DV_PAIR reason=', b'DV_RENDER reason=', b'vidall-dovi-reshape', b'vidall-dovi-fel-nlq'):
        check(marker in mpv, f'missing compiled mpv candidate marker {marker!r}')
    print('verified compiled cooperative scheduler and DV observation markers (not runtime)')
    audit_mpv_pc(root)
    check(meta['hostRecovery'] == audit_host_recovery_header(ndk, root), "preserve-host public ABI manifest differs")
    check(meta['hardwareOutputObservation'] == audit_hw_output_header(ndk, root), "hardware output observation ABI manifest differs")
    check(json.dumps(meta['dolbyVisionOutputObservation'], sort_keys=True, separators=(',', ':'), allow_nan=False) ==
          json.dumps(audit_dv_output_header(ndk, root), sort_keys=True, separators=(',', ':'), allow_nan=False),
          'DV output observation ABI manifest differs')
    baseline = json.loads((root / 'evidence/historical-host-recovery-static-validation.json').read_text())['api']['publicSymbols']
    check(set(baseline) == set(PLAN['historicalHostABI']['publicSymbols']) and len(baseline) == 64,
          "historic public ABI evidence changed")
    link = json.loads((root / "evidence/static-link-binding.json").read_text())
    staged = {Path(x["path"]).name: x["stagedSHA256"] for x in json.loads((root / "evidence/dependency-staging.json").read_text()) if x["path"].startswith("lib/") and x["path"].endswith(".a")}
    check(set(staged) == ARCHIVES and {x['name'] for x in link['archives']} == ARCHIVES | {'libplacebo.a'}, "static closure differs")
    check(link['unresolvedStrongObjectSymbolsAllowed'] is False and '-Wl,--no-undefined' in link['linkCommand'], "weak link policy")
    for row in link['archives']:
        check(row['confirmedMembers'] > 0 and row['confirmedMembers'] == len(set(row['traceMembers']) & set(row['mapMembers'])), "static member evidence differs")
        if row['name'] in staged:
            check(row['sha256'] == staged[row['name']], "static archive provenance differs")
    check(runtime_elf(ndk, root) == json.loads((root / "evidence/COMBINED-ELF-REPORT.json").read_text()),
          "combined ELF evidence differs")
    check(audit_elf(ndk, root) == json.loads((root / "evidence/ELF-REPORT.json").read_text()),
          "FFmpeg ELF evidence differs")
    print(json.dumps({k: meta[k] for k in ("id", "producerCommit", "targetAbi", "source", "libraries", "hostRecovery", "hardwareOutputObservation", "dolbyVisionOutputObservation",
                                         "formalArtifactAllowed", "targetRuntimeVerified")}, indent=2))
    print("verified downloaded combined SDK", pinned)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sdk", type=Path, required=True)
    p.add_argument("--manifest-sha256", required=True)
    p.add_argument("--producer-commit", required=True)
    p.add_argument("--ndk", type=Path, required=True)
    a = p.parse_args()
    verify(a.sdk.resolve(), a.manifest_sha256, a.producer_commit, a.ndk.resolve())
