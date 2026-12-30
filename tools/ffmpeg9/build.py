#!/usr/bin/env python3
"""Build a separate FFmpeg 9.1 ARM64 OHOS SDK candidate (not a formal release)."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess

from port import HERE, LOCK, LEGACY, TOOLS, check_sha, checkout, sha

TLS_ARCHIVES = {"libgnutls.a", "libtasn1.a", "libnettle.a",
                "libhogweed.a", "libgmp.a", "libz.a"}
TLS_NAMES = ("zlib-", "gmp-", "nettle-", "libtasn1-", "gnutls-")
TLS_PC = {"gnutls.pc", "libtasn1.pc", "nettle.pc", "hogweed.pc",
          "gmp.pc", "gmpxx.pc", "zlib.pc"}
LIBRARIES = {
    f"{library}.so.{version[0]}" for library, version in LOCK["abi"].items()
}
SDK_ID = "ffmpeg9.1-ohcodec-no-smb"
REQUIRED_COMPONENTS = (
    "HTTP_PROTOCOL", "HTTPS_PROTOCOL", "TLS_PROTOCOL", "HLS_DEMUXER",
    "MATROSKA_DEMUXER", "MOV_DEMUXER", "MPEGTS_DEMUXER",
    "H264_DECODER", "HEVC_DECODER", "H264_OH_DECODER", "HEVC_OH_DECODER",
    "AV3A_OH_DECODER", "AV3A_PARSER", "AV3A_DEMUXER",
    "HEVC_MP4TOANNEXB_BSF", "DOVI_SPLIT_BSF", "DOVI_RPU_BSF",
)
SYMBOL_VERSION = re.compile(r"@LIB(?:AV(?:CODEC|FORMAT|FILTER|UTIL)|SW(?:SCALE|RESAMPLE))_[0-9]+")


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def run(command, **kwargs):
    subprocess.run(command, check=True, **kwargs)


def capture(command):
    return subprocess.check_output(command, text=True, errors="replace")


def inventory(root):
    rows = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            check(path.resolve().is_relative_to(root.resolve()) and path.exists(),
                  f"SDK symlink escapes or is broken: {path}")
        if path.is_file():
            row = {"path": path.relative_to(root).as_posix(),
                   "size": path.stat().st_size, "sha256": sha(path)}
            if path.is_symlink():
                row["symlink"] = os.readlink(path)
            rows.append(row)
    return rows


def run_log(command, log, **kwargs):
    with log.open("w") as f:
        try:
            run(command, stdout=f, stderr=subprocess.STDOUT, **kwargs)
        except subprocess.CalledProcessError:
            # Include the actual error in CI, retain complete log as an artifact.
            print(log.read_text(errors="replace")[-12000:])
            raise


def clean_env():
    env = dict(os.environ)
    for key in tuple(env):
        if key in {"CFLAGS", "CXXFLAGS", "CPPFLAGS", "LDFLAGS", "CPATH", "LIBRARY_PATH",
                   "C_INCLUDE_PATH", "CPLUS_INCLUDE_PATH", "SDKROOT", "MACOSX_DEPLOYMENT_TARGET",
                   "OHOS_LLVM_BIN", "OHOS_SYSROOT"} or key.startswith("PKG_CONFIG"):
            env.pop(key)
    return env


def canonicalize_runtime(sdk):
    """Publish only the six regular SONAME files, not development symlink aliases."""
    lib = (sdk / "lib").resolve()
    for library, version in LOCK["abi"].items():
        major_name = f"{library}.so.{version[0]}"
        major = lib / major_name
        actual = major.resolve(strict=True)
        full_name = f"{library}.so." + ".".join(map(str, version))
        check(actual.parent == lib and actual.is_file() and actual.name in (major_name, full_name),
              f"unexpected library path: {major_name}: {actual}")
        aliases = list(lib.glob(f"{library}.so*"))
        check(aliases and all(p.resolve(strict=True) == actual for p in aliases),
              f"nonmatching runtime aliases: {library}")
        original_sha = sha(actual)
        for alias in aliases:
            if alias.is_symlink():
                alias.unlink()
        if actual != major:
            actual.rename(major)
        check(not major.is_symlink() and sha(major) == original_sha, f"runtime bytes changed: {major_name}")
        check(list(lib.glob(f"{library}.so*")) == [major], f"unexpected extra alias: {library}")
    return lib


def relocate_pkgconfig(sdk):
    # Shared-only linker contract; consumers may create their unversioned
    # build-time aliases in an independent staging prefix after SDK verification.
    names = {library.removeprefix("lib"): f"{library}.so.{version[0]}"
             for library, version in LOCK["abi"].items()}
    linker = re.compile(r"(?<!\S)-l(" + "|".join(names) + r")(?!\S)")
    for pc in (sdk / "lib/pkgconfig").glob("*.pc"):
        content = pc.read_text()
        check(content.count("prefix=/opt/ohos-ffmpeg9") == 1, f"unexpected pkgconfig prefix {pc}")
        content = content.replace("prefix=/opt/ohos-ffmpeg9", "prefix=${pcfiledir}/../..", 1)
        # FFmpeg emits literal libdir/includedir, not necessarily ${prefix}.
        content = content.replace("/opt/ohos-ffmpeg9/", "${prefix}/")
        check("/opt/ohos-ffmpeg9" not in content, f"unrelocated SDK path in {pc}")
        content = linker.sub(lambda m: f"-l:{names[m.group(1)]}", content)
        pc.write_text(content)
        key = pc.stem
        if key in LOCK["abi"]:
            major = LOCK["abi"][key][0]
            check(f"-l:{key}.so.{major}" in content, f"pkg-config lacks exact SONAME: {pc}")


def audit_cooperative_codec(root):
    # Presence only: compile-time binding, not actual decoder/scheduler runtime.
    codec = (root / "lib" / f"libavcodec.so.{LOCK['abi']['libavcodec'][0]}").read_bytes()
    for marker in (b"ohcodec_async_receive\0", b"ohcodec_retry_pending\0", b"OHCodec progress wait:", b"OHCodec progress flush:", b"ohcodec_async_eof\0", b"ohcodec_perf_observation\0", b"OHCodec perf v1"):
        check(marker in codec, f"missing compiled cooperative codec marker {marker!r}")
    print("verified compiled cooperative OHCodec option/observation markers")



def audit_pkgconfig(sdk):
    """Ask real pkg-config to resolve public flags from this exact installed tree."""
    sdk = sdk.resolve()
    env = clean_env()
    env.update(PKG_CONFIG_PATH=str(sdk / "lib/pkgconfig"),
               PKG_CONFIG_LIBDIR=str(sdk / "lib/pkgconfig"), PKG_CONFIG_SYSROOT_DIR="")
    for library, version in LOCK["abi"].items():
        def query(flag):
            return subprocess.check_output(["pkg-config", flag, library], text=True, env=env).strip()
        check(query("--modversion") == ".".join(map(str, version)), f"wrong package version {library}")
        cflags, libs = shlex.split(query("--cflags")), shlex.split(query("--libs"))
        includes = {Path(arg[2:]).resolve() for arg in cflags if arg.startswith("-I")}
        directories = {Path(arg[2:]).resolve() for arg in libs if arg.startswith("-L")}
        check(sdk / "include" in includes and all(p.is_relative_to(sdk) and p.is_dir() for p in includes),
              f"pkg-config header root differs {library}: {includes}")
        check(sdk / "lib" in directories and all(p.is_relative_to(sdk) and p.is_dir() for p in directories),
              f"pkg-config link root differs {library}: {directories}")
        name = f"{library}.so.{version[0]}"
        check(f"-l:{name}" in libs and (sdk / "lib" / name).is_file(), f"pkg-config SONAME differs {library}")
    print("pkg-config verified all 6 exact versions, include directories and SONAME paths")


def audit_tls_peer_pin_contract(source):
    check(json.dumps(source["tlsPeerPin"], sort_keys=True, separators=(",", ":"), allow_nan=False) ==
          json.dumps(LOCK["tlsPeerPin"], sort_keys=True, separators=(",", ":"), allow_nan=False),
          "TLS peer pin source contract differs")
    check(json.dumps(source["httpsIgnoreScope"], sort_keys=True, separators=(",", ":"), allow_nan=False) ==
          json.dumps(LOCK["httpsIgnoreScope"], sort_keys=True, separators=(",", ":"), allow_nan=False),
          "Scoped HTTPS exception source contract differs")


def audit_tls_peer_pin(root):
    # Static marker capability only; actual protocol regression is a separate
    # real FFmpeg/GnuTLS host gate, not a target TLS runtime claim.
    fmt = (root / "lib" / f"libavformat.so.{LOCK['abi']['libavformat'][0]}").read_bytes()
    for marker in (b"vidall_peer_cert_sha256\0", b"Invalid pinned TLS client configuration",
                   b"Pinned TLS leaf fingerprint mismatch", b"Pinned TLS requires a supported HTTPS client",
                   b"Pinned TLS request cannot change URL or protocol", b"Pinned TLS option must not originate in URI query"):
        check(marker in fmt, f"missing compiled TLS leaf pin marker {marker!r}")
    for marker in (b"vidall_https_ignore_origin\0", b"Invalid scoped HTTPS certificate exception",
                   b"Scoped HTTPS certificate exception cannot change resource or policy",
                   b"Scoped HTTPS certificate exception cannot reuse a different request",
                   b"Scoped HTTPS certificate exception requires HTTP client"):
        check(marker in fmt, f"missing scoped HTTPS exception marker {marker!r}")
    print("verified compiled GnuTLS exact leaf pin and scoped exception capability markers")


def audit_elf(ndk, sdk):
    audit_tls_peer_pin(sdk)
    rows, provides, requires = [], {}, {}
    for name in sorted(LIBRARIES):
        path = sdk / "lib" / name
        check(path.is_file(), f"missing SDK: {name}")
        elf = capture([str(ndk / "llvm/bin/llvm-readelf"), "-h", "-d", str(path)])
        check(all(re.search(p, elf) for p in
                  (r"Class:\s+ELF64", r"Machine:\s+AArch64", r"Type:\s+DYN", r"Data:.*little endian")),
              f"wrong target: {name}")
        soname = re.findall(r"\(SONAME\).*?\[([^\]]+)\]", elf)
        needed = sorted(set(re.findall(r"\(NEEDED\).*?\[([^\]]+)\]", elf)))
        check(soname == [name], f"wrong SONAME: {name}: {soname}")
        for need in needed:
            if re.match(r"lib(?:av(?:codec|format|filter|util)|sw(?:scale|resample))\.so\.", need):
                check(need in LIBRARIES, f"foreign FFmpeg ABI dependency: {name}, {need}")
            check(not re.search(r"lib(?:smbclient|samba|krb5|talloc|tevent|gnutls|nettle|hogweed|gmp|tasn1)", need),
                  f"unexpected dynamic TLS/Samba dependency: {name}: {need}")
        check(not re.search(r"\((?:RPATH|RUNPATH)\)", elf), f"unexpected build RPATH: {name}")
        nm = str(ndk / "llvm/bin/llvm-nm")
        def symbols(mode):
            return {line.split()[0] for line in capture([nm, "-D", mode, "--format=posix", str(path)]).splitlines()
                    if line.split()}
        exports = symbols("--defined-only")
        imports = symbols("--undefined-only")
        check(not any(x.split("@")[0].startswith(("vidall_parse_peer_pin", "vidall_verify_peer_pin", "vidall_peer_pin", "reject_vidall_pin_query", "vidall_query_pin_present", "vidall_ignore_", "vidall_lan_authority", "vidall_decimal")) for x in exports | imports),
              f"private TLS pin helper leaked: {name}")
        check(not any("smbc_" in x or "libsmbclient" in x for x in exports | imports),
              f"Samba symbol leakage: {name}")
        provides[name] = {s.replace("@@", "@") for s in exports}
        requires[name] = {s.replace("@@", "@") for s in imports if SYMBOL_VERSION.search(s)}
        rows.append({"name": name, "soname": soname[0], "needed": needed,
                     "size": path.stat().st_size, "sha256": sha(path),
                     "exports": sorted(exports), "ffmpegVersionedImports": sorted(requires[name])})
    for row in rows:
        available = set().union(*(provides.get(lib, set()) for lib in row["needed"]))
        missing = requires[row["name"]] - available
        check(not missing, f"unresolved versioned FFmpeg symbols: {row['name']}: {sorted(missing)}")
    check("av_ohcodec_release_buffer@LIBAVCODEC_63" in provides["libavcodec.so.63"],
          "opaque OHCodec release ABI disappeared")
    check("ohcodec_smb_runtime_configure_v1@LIBAVFORMAT_63" in provides["libavformat.so.63"],
          "no-SMB startup ABI disappeared")
    return rows


def build(args):
    out, ndk = args.output.resolve(), args.ndk.resolve()
    check(not out.exists(), "new output directory required")
    check(args.jobs >= 1, "jobs must be positive")
    compiler = ndk / "llvm/bin/aarch64-unknown-linux-ohos-clang"
    check(compiler.is_file(), "missing target compiler")
    producer_root = HERE.parents[1]
    producer_commit = capture(["git", "-C", str(producer_root), "rev-parse", "HEAD"]).strip()
    check(not capture(["git", "-C", str(producer_root), "status", "--porcelain", "--untracked-files=all"]).strip(),
          "SDK producer checkout must be clean; use an output outside the repository")
    check(not out.is_relative_to(producer_root), "output must be outside producer checkout")

    out.mkdir(parents=True)
    source = out / "source"
    checkout(args.ffmpeg_git.resolve(), source)
    save(out / "source-inventory.json", inventory(source))
    env = clean_env()
    env.update(LC_ALL="C", TZ="UTC", PYTHONHASHSEED="1", SOURCE_DATE_EPOCH="1795114060",
               revision="9.1", REVISION="9.1", OHOS_NDK=str(ndk), OHOS_ARCH="arm64-v8a",
               WORK_DIR=str(out / "tls-work"), PREFIX=str(out / "tls"),
               SOURCE_CACHE=str(out / "downloads"), JOBS=str(args.jobs))
    tls_lock_file = TOOLS / "ffmpeg8/dependency-sources.lock.json"
    check_sha(tls_lock_file, "70912366853b2948affd3faeaaa862e9ce0b2de25f00494adb236d61d0ca8e47")
    run_log(["bash", str(TOOLS / "ffmpeg8/build-libsmbclient.sh"), "--tls-only"],
            out / "tls.log", env=env)
    deps = out / "tls"
    check({p.name for p in (deps / "lib").glob("*.a")} == TLS_ARCHIVES, "TLS static closure differs")
    check(not any(p.is_symlink() for p in deps.rglob("*")), "unexpected symlink in TLS prefix")
    check({p.name for p in (deps / "lib/pkgconfig").glob("*.pc")} <= TLS_PC
          and (deps / "lib/pkgconfig/gnutls.pc").is_file(), "unexpected TLS pkg-config metadata")
    check(all(p.suffix in {".a", ".la"} for p in (deps / "lib").iterdir() if p.is_file()),
          "unexpected dynamic library in TLS prefix")
    tls_sources = [x for x in json.loads(tls_lock_file.read_text())["sources"]
                   if x["name"].startswith(TLS_NAMES)]
    save(out / "tls-inputs.json", {"sources": tls_sources, "files": inventory(deps)})

    work = out / "build"
    work.mkdir()
    (work / "src").symlink_to(source, target_is_directory=True)
    (work / "deps").symlink_to(deps, target_is_directory=True)
    (work / "toolchain").symlink_to(ndk, target_is_directory=True)
    env = clean_env()
    env.update(LC_ALL="C", TZ="UTC", PYTHONHASHSEED="1", SOURCE_DATE_EPOCH="1795114060",
               revision="9.1", REVISION="9.1", PKG_CONFIG_PATH="./deps/lib/pkgconfig",
               PKG_CONFIG_LIBDIR="./deps/lib/pkgconfig", PKG_CONFIG_SYSROOT_DIR="")
    config = [
        "src/configure", "--prefix=/opt/ohos-ffmpeg9", "--arch=aarch64",
        "--target-os=linux", "--enable-cross-compile",
        "--cc=./toolchain/llvm/bin/aarch64-unknown-linux-ohos-clang",
        "--cxx=./toolchain/llvm/bin/aarch64-unknown-linux-ohos-clang++",
        "--ar=./toolchain/llvm/bin/llvm-ar", "--nm=./toolchain/llvm/bin/llvm-nm",
        "--ranlib=./toolchain/llvm/bin/llvm-ranlib", "--strip=./toolchain/llvm/bin/llvm-strip",
        "--sysroot=./toolchain/sysroot", "--extra-cflags=-fPIC -I./deps/include",
        "--extra-ldflags=-L./deps/lib", "--pkg-config-flags=--static",
        "--disable-static", "--enable-shared", "--enable-pic", "--disable-programs",
        "--disable-doc", "--disable-avdevice", "--disable-autodetect", "--disable-xlib",
        "--disable-sdl2", "--enable-network", "--enable-gnutls", "--disable-libsmbclient",
        "--enable-gpl", "--enable-version3", "--disable-nonfree", "--enable-ohcodec",
        "--enable-bsf=dovi_split",
    ]
    commands = [config, ["make", f"-j{args.jobs}"], ["make", "install", f"DESTDIR={out / 'install'}"]]
    save(out / "commands.json", commands)
    for i, command in enumerate(commands):
        run_log(command, out / f"build-{i}.log", cwd=work, env=env)
    components = (work / "config_components.h").read_text().splitlines()
    check(all(f"#define CONFIG_{name} 1" in components for name in REQUIRED_COMPONENTS),
          "FFmpeg required decode/demux/BSF capability not built")
    check("#define CONFIG_LIBSMBCLIENT_PROTOCOL 0" in components, "Samba must stay off")
    cfg = (work / "config.h").read_text()
    check("#define CONFIG_GNUTLS 1" in cfg.splitlines(), "TLS must use GnuTLS")
    check("MP_OHCODEC_" not in cfg, "diagnostic build macros forbidden in normal candidate")
    sdk = out / "sdk"
    (out / "install/opt/ohos-ffmpeg9").rename(sdk)
    canonicalize_runtime(sdk)
    relocate_pkgconfig(sdk)
    audit_pkgconfig(sdk)
    for header in ("libavcodec/ohcodec_buffer.h", "libavformat/ohcodec_smb_runtime.h"):
        check((sdk / "include" / header).is_file(), f"missing public ABI header {header}")

    evidence = sdk / "evidence"
    evidence.mkdir()
    for name in ("source-inventory.json", "tls-inputs.json", "commands.json"):
        shutil.copyfile(out / name, evidence / name)
    for name in ("sources.lock.json", "manual-edits.json", "eos-drain-edits.json", "cooperative-receive-edits.json", "perf-eof-edits.json", "tls-peer-pin-edits.json", "port.py", "build.py"):
        shutil.copyfile(HERE / name, evidence / name)
    for name in ("config.h", "config_components.h", "libavcodec/bsf_list.c",
                 "libavformat/protocol_list.c"):
        shutil.copyfile(work / name, evidence / Path(name).name)
    save(evidence / "toolchain.json", {"compilerSHA256": sha(compiler),
         "compilerVersion": capture([str(compiler), "--version"]),
         "ndkFiles": inventory(ndk)})
    save(evidence / "ELF-REPORT.json", audit_elf(ndk, sdk))
    licenses = sdk / "licenses"
    licenses.mkdir(exist_ok=False)
    for file in (out / "source").glob("COPYING*"):
        shutil.copyfile(file, licenses / file.name)
    (licenses / "static-dependencies").mkdir()
    for row in json.loads((LEGACY / "inputs.lock.json").read_text())["dependencyLicenses"]:
        if row["path"].startswith(("samba-", "popt-")):
            continue
        file = LEGACY / "licenses" / row["path"]
        check_sha(file, row["sha256"])
        shutil.copyfile(file, licenses / "static-dependencies" / file.name)
    check(not any(p.is_symlink() for p in sdk.rglob('*')), 'candidate SDK must contain only regular files')
    files = inventory(sdk)
    libraries = [row for row in files if row["path"] in {f"lib/{name}" for name in LIBRARIES}]
    check(len(libraries) == len(LIBRARIES), "incomplete runtime library set")
    save(evidence / "sbom.json", {"schemaVersion": 1, "format": "project inventory",
         "ffmpegSource": LOCK["upstream"], "tlsSourceSelection": tls_sources,
         "runtime": libraries, "completeSupplyChainCertification": False})
    save(sdk / "manifest.json", {
        "schemaVersion": 1, "id": SDK_ID, "producer": "ohos_ijkplayer",
        "producerCommit": producer_commit, "targetAbi": "arm64-v8a",
        "source": {"version": LOCK["upstream"]["version"], "ffmpegCommit": LOCK["upstream"]["commit"],
                   "legacyRecovery": LOCK["legacy"], "tlsPeerPin": LOCK["tlsPeerPin"],
                   "httpsIgnoreScope": LOCK["httpsIgnoreScope"]},
        "abi": LOCK["abi"], "formalArtifactAllowed": False,
        "diagnosticInjection": False, "targetRuntimeVerified": False,
        "libraries": libraries, "files": inventory(sdk),
    })
    print(sdk, "manifest SHA256:", sha(sdk / "manifest.json"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg-git", required=True, type=Path)
    parser.add_argument("--ndk", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--jobs", default=4, type=int)
    build(parser.parse_args())
