#!/usr/bin/env python3
"""Verify and package the no-SMB ARM64 SDK with unchanged Player mpv/libc++."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess

from build import HERE, LIBRARIES, inventory, sha, write_json

BASELINE_COMMIT = "6613080a8449a4bc61e4c345b96a455dd5e914ce"
BASELINE_MANIFEST = "11bddff4b1e750878193395a394adbb27840a27b5e7dbdf9abb2c528a46f49e7"
UNCHANGED = ("libmpv.so", "libc++_shared.so")
FF_VERSION = re.compile(r"@LIB(?:AV(?:CODEC|FORMAT|FILTER|UTIL)|SW(?:SCALE|RESAMPLE))_\d+$")
SMB_MARKER = re.compile(r"(?<![a-z0-9])(?:_?smbc_|libsmbclient|samba|_?tevent|_?talloc|_?krb5)", re.I)
LITERAL_ORIGIN = {
    "libavformat.so.62": {
        "Samba": "FFmpeg libavformat/id3v1.c: ID3 music genre #114",
        **{s: "GnuTLS X.509 SAN/ASN.1 principal-name parser (not libkrb5)" for s in (
            "GNUTLS.KRB5PrincipalName", "KRB5PrincipalName", "krb5.c",
            "_gnutls_krb5_der_to_principal", "_gnutls_krb5_principal_to_der",
        )},
    },
    "libmpv.so": {"talloc_ctx": "mpv internal ta allocator (not Samba libtalloc)"},
}


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def run(*command):
    return subprocess.check_output(command, text=True, errors="replace")


def symbols(bin_dir, library, mode):
    return {tuple(line.split()[:2]) for line in
            run(bin_dir / "llvm-nm", "-D", mode, "--format=posix", library).splitlines()}


def elf(bin_dir, library):
    dump = run(bin_dir / "llvm-readelf", "-h", "-d", library)
    for tag in (r"Class:\s+ELF64", r"Machine:\s+AArch64", r"Type:\s+DYN", r"Data:.*little endian"):
        require(re.search(tag, dump), f"错误的 ELF ABI：{library}")
    soname = re.findall(r"\(SONAME\).*?\[([^\]]+)\]", dump)
    needed = set(re.findall(r"\(NEEDED\).*?\[([^\]]+)\]", dump))
    return soname, needed


def audit(bin_dir, previous, candidate):
    rows, providers, imports = [], {}, {}
    for name in LIBRARIES + UNCHANGED:
        old, new = previous / name, candidate[name]
        before_soname, before_needed = elf(bin_dir, old)
        soname, needed = elf(bin_dir, new)
        require(soname == before_soname == [name],
                f"SONAME 不兼容：{name} {before_soname} -> {soname}")
        require(not needed - before_needed, f"新增 DT_NEEDED：{name}: {sorted(needed - before_needed)}")
        old_exports = symbols(bin_dir, old, "--defined-only")
        exports = symbols(bin_dir, new, "--defined-only")
        require(old_exports == exports, f"动态导出差异 {name}: removed={sorted(old_exports - exports)} "
                f"added={sorted(exports - old_exports)}")
        undefined = symbols(bin_dir, new, "--undefined-only")
        imports[name] = {s for s, _ in undefined if FF_VERSION.search(s)}
        providers[name] = {s.replace("@@", "@") for s, _ in exports}
        marker_exceptions = LITERAL_ORIGIN.get(name, {})
        strings = set(run("strings", "-a", new).splitlines())
        # Exact documented literals only; no exception is made for ELF symbols.
        matches = {s for s in strings - marker_exceptions.keys() if SMB_MARKER.search(s)}
        matches |= {s for s in needed | {s for s, _ in exports | undefined} if SMB_MARKER.search(s)}
        require(not matches, f"Samba 残留 {name}: {sorted(matches)[:20]}")
        rows.append(dict(name=name, previousBytes=old.stat().st_size, size=new.stat().st_size,
                         previousSHA256=sha(old), sha256=sha(new), soname=soname, needed=sorted(needed),
                         exportCount=len(exports), ffmpegImportCount=len(imports[name]),
                         sambaMarkers=sorted(matches),
                         unrelatedLiterals={s: marker_exceptions[s] for s in sorted(strings & marker_exceptions.keys())}))
    for row in rows:
        provided = set().union(*(providers.get(lib, set()) for lib in row["needed"]))
        missing = imports[row["name"]] - provided
        require(not missing, f"未解析的 FFmpeg 版本符号 {row['name']}: {sorted(missing)}")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for param in ("sdk", "baseline", "ndk", "output"):
        parser.add_argument(f"--{param}", required=True, type=Path)
    a = parser.parse_args()
    sdk, baseline, ndk, out = (p.resolve() for p in (a.sdk, a.baseline, a.ndk, a.output))
    require(not out.exists(), "输出目录必须不存在")
    require(sha(baseline / "manifest.json") == BASELINE_MANIFEST, "Player 基线 manifest 摘要不一致")
    old = json.loads((baseline / "manifest.json").read_text())
    for category in ("libraries", "headers", "evidence", "licenses"):
        for row in old[category]:
            require(sha(baseline / row["path"]) == row["sha256"], f"Player 基线文件不匹配：{row['path']}")
    sdk_meta = json.loads((sdk / "manifest.json").read_text())
    require(sdk_meta["id"] == "phase30-close-recovery-no-smb", "需要无 SMB 的 SDK")
    require([p for p in inventory(sdk) if p["path"] != "manifest.json"] == sdk_meta["files"],
            "生产 SDK 文件与 manifest 不一致")
    upstream = HERE.parents[2]
    require(not run("git", "-C", upstream, "status", "--porcelain", "--untracked-files=all").strip(),
            "交付时生产者 checkout 必须干净")
    commit = run("git", "-C", upstream, "rev-parse", "HEAD").strip()
    for name, digest in json.loads((sdk / "evidence/recipe-digests.json").read_text()).items():
        path = HERE / name if name == "build.py" else HERE.parent / name
        if name.startswith("phase28/"):
            path = HERE.parents[1] / name
        require(sha(path) == digest, f"构建时的生产者配方与当前提交不匹配：{name}")
    # These copies are already inventoried in the SDK manifest. Bind them to
    # the checkout too, so a build with older inputs cannot claim this commit.
    for name in ("recover.patch", "inputs.lock.json"):
        require(sha(sdk / "evidence" / name) == sha(HERE / name),
                f"构建时的恢复补丁或输入锁与当前提交不匹配：{name}")
    require(sdk_meta["source"]["noSmbABISHA256"] == sha(HERE / "no-smb-abi.c"),
            "构建时的 SMB ABI 兼容入口与当前提交不匹配")
    old_sdk = json.loads((baseline / "provenance/ffmpeg-recovery-sdk.json").read_text())
    previous_headers = {r["path"]: r["sha256"] for r in old_sdk["files"] if r["path"].startswith("include/")}
    current_headers = {f"include/{r['path']}": r["sha256"] for r in inventory(sdk / "include")}
    allowed = {"include/libavformat/ohcodec_smb_runtime.h"}  # documentation only
    require(previous_headers.keys() == current_headers.keys() and
            {k for k in previous_headers if previous_headers[k] != current_headers[k]} <= allowed,
            "FFmpeg 安装头文件发生意外变化")
    previous = baseline / "arm64-v8a"
    candidate = {name: sdk / "lib" / name for name in LIBRARIES}
    candidate.update({name: previous / name for name in UNCHANGED})
    rows = audit(ndk / "llvm/bin", previous, candidate)
    fmt = next(r for r in rows if r["name"] == "libavformat.so.62")
    require(fmt["size"] < fmt["previousBytes"], "libavformat 未瘦身")

    out.mkdir(parents=True)
    (out / "arm64-v8a").mkdir()
    evidence = out / "provenance"
    evidence.mkdir()
    for name, file in candidate.items():
        shutil.copyfile(file, out / "arm64-v8a" / name)
    shutil.copytree(sdk / "include", out / "include")
    shutil.copytree(baseline / "include/mpv", out / "include/mpv")
    shutil.copytree(baseline / "licenses", out / "licenses",
                    ignore=shutil.ignore_patterns("ffmpeg-dependencies", "index.json"))
    shutil.copytree(sdk / "licenses/static-dependencies", out / "licenses/ffmpeg-dependencies")
    sdk_manifest = "ffmpeg-recovery-sdk.json"
    shutil.copyfile(sdk / "manifest.json", evidence / sdk_manifest)
    shutil.copytree(sdk / "evidence", evidence / "ffmpeg-build")
    for name in ("normal-compile-binding.json", "mpv-build-profile.json", "mpv-tools.json",
                 "mpv-script-identity.json", "mpv-link-inputs.json"):
        shutil.copyfile(baseline / "provenance" / name, evidence / name)
    compat = "ffmpeg-recovery-compatibility.json"
    write_json(evidence / compat, {
        "schemaVersion": 1, "mpvRebuilt": False, "targetRuntimeVerified": False, "libraries": rows,
        "ffmpegHeadersCompared": len(previous_headers),
        "headerDocumentationChangesAllowed": sorted(allowed),
        "baselineTotalBytes": sum(r["previousBytes"] for r in rows), "size": sum(r["size"] for r in rows),
    })
    tls_sources = json.loads((HERE.parent / "dependency-sources.lock.json").read_text())["sources"]
    tls_sources = [s for s in tls_sources if s["name"].split("-")[0] in {"zlib", "gmp", "nettle", "libtasn1", "gnutls"}]
    write_json(evidence / "source-lock.json", {
        "schemaVersion": 1, "producer": "ohos_ijkplayer", "producerCommit": commit,
        "buildOrigin": "local", "ffmpegRuntime": {"manifest": sdk_manifest,
        "manifestSHA256": sha(evidence / sdk_manifest), "compatibility": compat,
        "compatibilitySHA256": sha(evidence / compat)},
        "tlsSourceSelection": tls_sources,
        "unchangedPlayerInputs": {"playerCommit": BASELINE_COMMIT, "manifestSHA256": BASELINE_MANIFEST,
        "sourceLockSHA256": sha(baseline / "provenance/source-lock.json"), "libraries": list(UNCHANGED),
        "compileEvidenceAppliesTo": "historical libmpv.so build only, not the new FFmpeg bytes"},
    })
    def section(category):
        return [dict(r, path=f"{category}/{r['path']}") for r in inventory(out / category)]
    write_json(out / "licenses/index.json", {"schemaVersion": 1, "files": section("licenses")})
    write_json(evidence / "sbom.json", {"schemaVersion": 1, "format": "project inventory",
        "runtime": section("arm64-v8a"), "tlsBuildInputs": [s["name"] for s in tls_sources],
        "mpvStaticLinkEvidence": "mpv-link-inputs.json", "licenseIndex": "../licenses/index.json",
        "sourceLock": "source-lock.json"})
    write_json(out / "manifest.json", {"schemaVersion": 1, "id": "004-normal-core-no-smb",
        "architecture": "arm64-v8a", "formalArtifactAllowed": False, "resources": [],
        "compileDefinitions": old["compileDefinitions"], "compileDefinitionsScope": "libmpv.so",
        "ffmpegCompileDefinitions": [], "requiredExports": old["requiredExports"],
        "libraries": section("arm64-v8a"), "headers": section("include"), "licenses": section("licenses"),
        "evidence": section("provenance"), "ffmpegRecovery": f"provenance/{sdk_manifest}",
        "compileEvidence": "provenance/normal-compile-binding.json", "producerBinding": "provenance/source-lock.json"})
    (out / "SHA256SUMS").write_text("".join(f"{r['sha256']}  {r['path']}\n" for r in inventory(out)))
    print(out)


if __name__ == "__main__":
    main()
