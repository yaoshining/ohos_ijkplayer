#!/usr/bin/env python3
"""Build a new, coherent FFmpeg 9.1 + mpv 0.42 ARM64 candidate from source.

The Phase18 source/target-overlay bundle remains unchanged. Only its freshly
compiled ten dependency archives and its single mixed diagnostic SDK enter
this build; its historical FFmpeg/mpv/LP artifacts never enter this path.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tarfile

from build import LIBRARIES, SYMBOL_VERSION, audit_elf, capture, check, clean_env, inventory, run, run_log, save
from port import HERE, check_sha, sha

PLAN = json.loads((HERE / "combined-sources.lock.json").read_text())["source"]
EIGHT = LIBRARIES | {"libmpv.so", "libc++_shared.so"}
ARCHIVES = {"libass.a", "libfontconfig.a", "libfreetype.a", "libfribidi.a", "libharfbuzz.a",
            "liblcms2.a", "liblua.a", "libxml2.a", "libshaderc_combined.a", "libdovi.a"}
PC = {"libass", "fontconfig", "freetype2", "fribidi", "harfbuzz", "lcms2",
      "lua", "libxml-2.0", "shaderc", "dovi"}
TERMINAL = {"mpv_ohcodec_terminal_api_version", "mpv_ohcodec_terminal_register",
            "mpv_ohcodec_terminal_enable", "mpv_ohcodec_terminal_snapshot"}
HOST_RECOVERY = {"mpv_host_recovery_api_version", "mpv_host_recovery_generation",
                 "mpv_host_recovery_audio_pending", "mpv_host_recovery_stop_audio",
                 "mpv_host_fault_snapshot", "mpv_host_loadfile_async"}
LEGACY_PUBLIC_API = set(PLAN["historicalHostABI"]["publicSymbols"])
HOST_RECOVERY_ABI = 0x00020000
HOST_RECOVERY_HEADER = "include/mpv/host_recovery_api.h"
HW_OUTPUT_HEADER = "include/mpv/host_hw_output_api.h"
HW_OUTPUT_ABI = 0x00010000
HW_OUTPUT_EXPORTS = {"mpv_host_hw_output_control_v1", "mpv_host_hw_output_snapshot_v1"}
DV_OUTPUT_HEADER = "include/mpv/host_dv_output_api.h"
DV_OUTPUT_ABI = 0x00010000
DV_OUTPUT_EXPORTS = {"mpv_host_dv_output_snapshot_v1"}


def gitstore(root, name, item):
    target = root / name
    run(["git", "init", "--bare", str(target)])
    run(["git", "-C", str(target), "fetch", "--depth=1", "--no-tags", item["url"], item["commit"]])
    got = capture(["git", "-C", str(target), "rev-parse", "FETCH_HEAD"]).strip()
    check(got == item["commit"], f"Git commit mismatch {name}")
    return target


def export(store, commit, target, archive):
    target.mkdir(parents=True, exist_ok=True)
    check(not any(target.iterdir()), f"archive target not empty: {target}")
    run(["git", "-C", str(store), "archive", "--format=tar", "--output", str(archive), commit])
    with tarfile.open(archive) as t:
        t.extractall(target, filter="data")
    return {"commit": commit, "archiveSHA256": sha(archive)}


def sources(out):
    git = out / "git"
    git.mkdir()
    src = out / "sources"
    archive = out / "source-archives"
    archive.mkdir()
    rows = {}
    stores = {}
    for name in ("mpv", "libplacebo"):
        item = PLAN[name]
        stores[name] = gitstore(git, name, item)
        rows[name] = export(stores[name], item["commit"], src / name, archive / (name + ".tar"))
    for i, item in enumerate(PLAN["submodules"]):
        entry = capture(["git", "-C", str(stores["libplacebo"]), "ls-tree", PLAN["libplacebo"]["commit"], item["path"]]).strip()
        check(entry.split()[:3] == ["160000", "commit", item["commit"]], f"submodule lock drift {item['path']}")
        store = gitstore(git, f"lp-submodule-{i}", item)
        rows[item["path"]] = export(store, item["commit"], src / "libplacebo" / item["path"],
                                    archive / f"lp-submodule-{i}.tar")
    patch_repo = PLAN["patchRepo"]
    git_patches = gitstore(git, "player-patches", patch_repo)
    patches = out / "patches"
    patches.mkdir()
    patch_rows = []
    historical = PLAN["historicalHostABI"]
    baseline_ref = patch_repo["commit"] + ":" + historical["path"]
    check(capture(["git", "-C", str(git_patches), "rev-parse", baseline_ref]).strip() == historical["gitBlob"],
          "stable preserve-host ABI source changed")
    baseline_data = subprocess.check_output(["git", "-C", str(git_patches), "show", baseline_ref])
    check(len(baseline_data) == historical["size"], "stable preserve-host ABI evidence size differs")
    baseline_path = out / "historical-host-recovery-static-validation.json"
    baseline_path.write_bytes(baseline_data)
    baseline_symbols = json.loads(baseline_data)["api"]["publicSymbols"]
    check(set(baseline_symbols) == LEGACY_PUBLIC_API and len(baseline_symbols) == 64,
          "stable preserve-host public ABI baseline differs")
    for item in patch_repo["patches"]:
        ref = patch_repo["commit"] + ":" + item["path"]
        check(capture(["git", "-C", str(git_patches), "rev-parse", ref]).strip() == item["gitBlob"],
              "patch git blob changed")
        path = patches / Path(item["path"]).name
        path.write_bytes(subprocess.check_output(["git", "-C", str(git_patches), "show", ref]))
        check(path.stat().st_size == item["size"], "patch size changed")
        target = src / item["target"]
        run(["git", "apply", "--check", str(path)], cwd=target)
        run(["git", "apply", str(path)], cwd=target)
        patch_rows.append({**item, "sha256": sha(path)})
    save(out / "source-binding.json", {"lock": PLAN, "exports": rows, "patches": patch_rows,
         "mpvFiles": inventory(src / "mpv"), "libplaceboFiles": inventory(src / "libplacebo")})
    return src


def stage_dependencies(phase, target):
    binding = json.loads((phase / "dependency-object-binding.json").read_text())
    pinned = {Path(row["archive"]).name: row for row in binding["components"]}
    check(set(pinned) == ARCHIVES, "ten freshly rebuilt Phase18 dependencies required")
    for name, row in pinned.items():
        p = Path(row["archive"]).resolve()
        check(p.is_relative_to(phase / "runs") and p.name == name, f"wrong Phase18 dependency path {p}")
        check_sha(p, row["sha256"])
    copied = []
    for root in (phase / "runs/native-01/prefix", phase / "runs/shaderc-01/prefix",
                 phase / "runs/dovi-01/install/usr/local"):
        for src in sorted(root.rglob("*")):
            if not src.is_file():
                continue
            rel = src.relative_to(root)
            if rel.parts[0] != "include" and src.name not in ARCHIVES and not (src.suffix == ".pc" and src.stem in PC):
                continue
            check(src.resolve().is_relative_to(root.resolve()), f"dependency source escapes {src}")
            dst = target / rel
            check(not dst.exists(), f"duplicate static dependency staging path {rel}")
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            if dst.suffix == ".pc":
                text = dst.read_text().replace("prefix=/usr/local", "prefix=${pcfiledir}/../..")
                # Relocate build prefixes (from the executed dependency recipes)
                # rather than silently using any historical host absolute path.
                text = text.replace(str(root), "${pcfiledir}/../..")
                dst.write_text(text)
                check("/Users/" not in text and "/out/phase18/" not in text, f"historical PC {dst}")
            if dst.name in ARCHIVES:
                check_sha(dst, pinned[dst.name]["sha256"])
            copied.append({"path": rel.as_posix(), "source": str(src), "sourceSHA256": sha(src),
                           "stagedSHA256": sha(dst)})
    check({p.name for p in (target / "lib").glob("*.a")} == ARCHIVES, "static dependency stage differs")
    save(target.parent / "dependency-staging.json", copied)


def meson_cross(path, ndk, pkg, flags, link):
    llvm = ndk / "llvm/bin"
    binaries = {"c": str(llvm / "clang"), "cpp": str(llvm / "clang++"), "ar": str(llvm / "llvm-ar"),
                "strip": str(llvm / "llvm-strip"), "c_ld": str(llvm / "ld.lld"),
                "cpp_ld": str(llvm / "ld.lld"), "pkg-config": str(pkg)}
    text = "[host_machine]\nsystem = 'linux'\ncpu_family = 'aarch64'\ncpu = 'arm64-v8a'\nendian = 'little'\n\n[binaries]\n"
    text += "\n".join(f"{k} = {v!r}" for k, v in binaries.items())
    text += "\n\n[properties]\nneeds_exe_wrapper = true\n\n[built-in options]\n"
    for k, v in {"c_args": flags, "cpp_args": flags, "c_link_args": link,
                 "cpp_link_args": link, "buildtype": "release", "wrap_mode": "nodownload"}.items():
        text += f"{k} = {v!r}\n"
    path.write_text(text)


def pkg_environment(paths, out):
    env = clean_env()
    env.update(LC_ALL="C", TZ="UTC", PYTHONHASHSEED="1", SOURCE_DATE_EPOCH="1795114060",
               PKG_CONFIG_PATH=os.pathsep.join(map(str, paths)),
               PKG_CONFIG_LIBDIR=os.pathsep.join(map(str, paths)), PKG_CONFIG_SYSROOT_DIR="",
               GIT_CEILING_DIRECTORIES=str(out), CCACHE_DISABLE="1")
    return env


def audit_static_link(mpbuild, deps, lp, build_log, map_file):
    """Bind actual linker argv and selected members, not staged archive names.

    pkg-config's relocatable prefix intentionally emits paths containing
    pkgconfig/../../lib. Compare the resolved paths to the staged files, while
    retaining the verbatim linker trace and map as independent selection proof.
    """
    expected = {name: (lp if name == "libplacebo.a" else deps) / "lib" / name
                for name in ARCHIVES | {"libplacebo.a"}}
    expected = {name: path.resolve(strict=True) for name, path in expected.items()}
    def resolved(raw):
        path = Path(raw)
        return (path if path.is_absolute() else mpbuild / path).resolve()
    lines = build_log.read_text(errors="replace").splitlines()
    commands = [line for line in lines if "-shared" in line and "-o libmpv.so" in line]
    check(len(commands) == 1, "actual verbose linker argv missing/ambiguous")
    argv = shlex.split(commands[0])
    check("-Wl,--no-undefined" in argv, "MPV must reject unresolved strong object symbols")
    linked = {name: set() for name in expected}
    for raw in argv:
        if raw.endswith(".a") and Path(raw).name in linked:
            linked[Path(raw).name].add(resolved(raw))
    member_pattern = re.compile(r"([^\s()]+\.a)\(([^()\r\n]+)\)")
    def selected(text, origin):
        members = {name: set() for name in expected}
        for raw, member in member_pattern.findall(text):
            name = Path(raw).name
            if name in expected:
                check(resolved(raw) == expected[name], f"{origin} archive differs: {raw}")
                members[name].add(member)
        return members
    trace_lines = [line for line in lines if line != commands[0] and member_pattern.search(line)]
    traced = selected("\n".join(trace_lines), "trace")
    mapped = selected(map_file.read_text(errors="replace"), "map")
    result = []
    for name in sorted(expected):
        check(linked[name] == {expected[name]}, f"actual linker input differs: {name}: {linked[name]}")
        common = traced[name] & mapped[name]
        check(common, f"no confirmed selected member for {name}: trace={len(traced[name])}, map={len(mapped[name])}")
        result.append({"name": name, "path": str(expected[name]), "sha256": sha(expected[name]),
                       "traceMembers": sorted(traced[name]), "mapMembers": sorted(mapped[name]),
                       "confirmedMembers": len(common)})
    print("actual static link member binding:", {row["name"]: row["confirmedMembers"] for row in result})
    return {"linkCommand": commands[0], "linkTrace": trace_lines, "archives": result,
            "source": "verbose ninja argv + actual ld.lld map/trace",
            "unresolvedStrongObjectSymbolsAllowed": False}


def build_mpv(out, phase, src, sdk, jobs):
    ndk = phase / "sdk"
    meson = shutil.which("meson")
    ninja = str(ndk / "build-tools/cmake/bin/ninja")
    pkg = shutil.which("pkg-config")
    check(meson and pkg and Path(ninja).is_file(), "fixed Phase18 build tools missing")
    deps = out / "deps"
    stage_dependencies(phase, deps)
    deps_pc = deps / "lib/pkgconfig"
    target = "aarch64-linux-ohos"
    common = [f"--target={target}", f"--sysroot={ndk / 'sysroot'}", "-fPIC", "-D__MUSL__=1",
              "-Wno-int-conversion", "-ffile-prefix-map=" + str(out) + "=/opt/vidall-source",
              "-I" + str(src / "libplacebo/3rdparty/Vulkan-Headers/include")]
    link = [f"--target={target}", "-fuse-ld=lld", "-lc++_shared"]
    plcross, mpvcross = out / "lp.ini", out / "mpv.ini"
    meson_cross(plcross, ndk, pkg, common, link)
    meson_cross(mpvcross, ndk, pkg, common, link + ["-Wl,-Map," + str(out / "mpv-link.map"), "-Wl,--trace", "-Wl,--no-undefined"])
    plenv = pkg_environment([deps_pc], out)
    version = subprocess.check_output([pkg, "--modversion", "dovi"], text=True, env=plenv).strip()
    check(version == PLAN["phase18"]["libdovi"]["version"], f"unexpected libdovi version {version}")
    plbuild, plprefix = out / "libplacebo-build", out / "libplacebo-install"
    pl_options = ["--default-library=static", "-Ddovi=enabled", "-Dlibdovi=enabled", "-Dlcms=enabled",
                  "-Dshaderc=enabled", "-Dvulkan=enabled", "-Dopengl=enabled", "-Ddemos=false", "-Dtests=false",
                  "-Dbench=false", "-Dunwind=disabled", "-Dxxhash=disabled"]
    commands = [
        [meson, "setup", str(plbuild), str(src / "libplacebo"), "--cross-file", str(plcross),
         "--prefix", str(plprefix), "--libdir", "lib", *pl_options],
        [ninja, "-C", str(plbuild), "-v", f"-j{jobs}"],
        [meson, "install", "-C", str(plbuild), "--no-rebuild"],
    ]
    for i, command in enumerate(commands):
        run_log(command, out / f"libplacebo-{i}.log", env=plenv)
    check((plprefix / "lib/libplacebo.a").is_file(), "libplacebo must be linked statically")
    config = (plprefix / "include/libplacebo/config.h").read_text()
    for key in ("DOVI", "LIBDOVI", "VULKAN", "OPENGL", "SHADERC"):
        check(f"#define PL_HAVE_{key} 1" in config, f"missing libplacebo capability {key}")
    # Only independent staging may have build-time unversioned aliases.
    ffs = out / "ffmpeg-link-stage"
    shutil.copytree(sdk, ffs)
    for name in LIBRARIES:
        alias = ffs / "lib" / name.rsplit(".", 1)[0]
        alias.symlink_to(name)
    mpenv = pkg_environment([plprefix / "lib/pkgconfig", ffs / "lib/pkgconfig", deps_pc], out)
    mpbuild = out / "mpv-build"
    prefix = "/opt/vidall-player"
    mpopts = ["--default-library=shared", "-Dstrip=false", "-Dopensles=disabled", "-Dohos=enabled",
              "-Degl-ohos=enabled", "-Dvulkan=enabled", "-Dshaderc=enabled", "-Dlua=enabled", "-Dgpl=true",
              "-Dbuild-date=false", "-Dcplayer=false", "-Dlibmpv=true", "-Dmanpage-build=disabled"]
    more = [
        [meson, "setup", str(mpbuild), str(src / "mpv"), "--cross-file", str(mpvcross),
         "--prefix", prefix, "--libdir", "lib", *mpopts],
        [ninja, "-C", str(mpbuild), "-v", f"-j{jobs}"],
        [meson, "install", "-C", str(mpbuild), "--no-rebuild"],
    ]
    for i, command in enumerate(more):
        env = dict(mpenv, DESTDIR=str(out / "mpv-install")) if i == 2 else mpenv
        run_log(command, out / f"mpv-{i}.log", env=env)
    save(out / "combined-commands.json", commands + more)
    cfg = (mpbuild / "config.h").read_text()
    for key in ("OHOS", "EGL_OHOS", "VULKAN", "SHADERC", "LUA"):
        check(f"#define HAVE_{key} 1" in cfg, f"missing MPV capability {key}")
    check(not re.search(r"^#define MP_OHCODEC_(?:DIAGNOSTIC|LIFECYCLE_EXPERIMENT|HANDOFF_TEST|TRACE|TEST_RETURN_REPLACEMENT)\s+1", cfg, re.M),
          "diagnostic injection enabled")
    link_binding = audit_static_link(mpbuild, deps, plprefix, out / "mpv-1.log", out / "mpv-link.map")
    save(out / "static-link-binding.json", link_binding)
    installed = out / "mpv-install/opt/vidall-player"
    check((installed / "lib/libmpv.so").is_file(), "new libmpv install missing")
    check((installed / "include/mpv/ohcodec_terminal.h").is_file(), "terminal ABI header missing")
    audit_host_recovery_header(ndk, installed, src / "mpv/common/host_recovery_api.h")
    audit_hw_output_header(ndk, installed, src / "mpv/common/host_hw_output_api.h")
    audit_dv_output_header(ndk, installed, src / "mpv/common/host_dv_output_api.h")
    return installed, plprefix


def audit_mpv_pc(root):
    env = pkg_environment([root / "lib/pkgconfig"], root)
    def query(flag):
        return subprocess.check_output(["pkg-config", flag, "mpv"], text=True, env=env).strip()
    check(re.fullmatch(r"\d+\.\d+\.\d+", query("--modversion")), "missing real MPV client ABI metadata")
    flags, libs = shlex.split(query("--cflags")), shlex.split(query("--libs"))
    includes = {Path(x[2:]).resolve() for x in flags if x.startswith("-I")}
    dirs = {Path(x[2:]).resolve() for x in libs if x.startswith("-L")}
    check(root / "include" in includes and all(x.is_relative_to(root) and x.is_dir() for x in includes),
          "MPV pkg-config header root differs")
    check(root / "lib" in dirs and all(x.is_relative_to(root) and x.is_dir() for x in dirs) and
          ("-lmpv" in libs or "-l:libmpv.so" in libs), "MPV pkg-config shared link root differs")


def require_mpv_exports(exports):
    names = {sym.split("@")[0] for sym in exports}
    missing = (LEGACY_PUBLIC_API | TERMINAL | HOST_RECOVERY) - names
    check(not missing, f"MPV preserve-host/terminal dynamic ABI exports missing: {sorted(missing)}")
    leaked = {name for name in names if name.startswith(("mp_host_", "mp_ohcodec_terminal_", "mpv_ohcodec_handoff_test_", "host_probe_"))}
    check(not leaked, f"MPV internal recovery ABI leaked: {sorted(leaked)}")


def audit_host_recovery_header(ndk, root, source_header=None):
    header = root / HOST_RECOVERY_HEADER
    check(header.is_file() and not header.is_symlink(), "missing public preserve-host ABI header")
    if source_header is not None:
        check(source_header.is_file() and sha(source_header) == sha(header), "installed host recovery header not from compiled source")
    probe = """
#include <stddef.h>
#include <stdint.h>
#include <mpv/client.h>
#include <mpv/host_recovery_api.h>
#define SAME_TYPE(fn, type) _Generic(&(fn), type: 1, default: 0)
_Static_assert(MPV_HOST_RECOVERY_ABI_VERSION == 0x00020000u, "host recovery ABI v2");
_Static_assert(sizeof(mpv_host_fault_record) == 24, "fault record size");
_Static_assert(offsetof(mpv_host_fault_record, size) == 0, "fault size offset");
_Static_assert(offsetof(mpv_host_fault_record, session_id) == 8, "session identity offset");
_Static_assert(offsetof(mpv_host_fault_record, load_generation) == 16, "load identity offset");
_Static_assert(SAME_TYPE(mpv_host_recovery_api_version, uint32_t (*)(void)), "version signature");
_Static_assert(SAME_TYPE(mpv_host_recovery_generation, uint64_t (*)(void)), "generation signature");
_Static_assert(SAME_TYPE(mpv_host_recovery_audio_pending, unsigned (*)(void)), "audio pending signature");
_Static_assert(SAME_TYPE(mpv_host_recovery_stop_audio, void (*)(void)), "audio stop signature");
_Static_assert(SAME_TYPE(mpv_host_fault_snapshot, int (*)(mpv_host_fault_record *)), "fault snapshot signature");
_Static_assert(SAME_TYPE(mpv_host_loadfile_async, int (*)(struct mpv_handle *, uint64_t, uint64_t, const char **)),
               "load identity signature");
"""
    command = [str(ndk / "llvm/bin/clang"), "--target=aarch64-linux-ohos",
               "--sysroot=" + str(ndk / "sysroot"), "-I" + str(root / "include"),
               "-x", "c", "-std=c11", "-Werror", "-fsyntax-only", "-"]
    subprocess.run(command, input=probe, text=True, check=True)
    print("actual ARM64 preserve-host public ABI v2 layout and six signatures compiled; runtime pending")
    return {"abiVersion": HOST_RECOVERY_ABI, "header": HOST_RECOVERY_HEADER,
            "headerSHA256": sha(header), "exports": sorted(HOST_RECOVERY), "historicalRequiredPublicCount": len(LEGACY_PUBLIC_API),
            "historicalPublicGitBlob": PLAN["historicalHostABI"]["gitBlob"], "targetRuntimeVerified": False}


def audit_hw_output_header(ndk, root, source_header=None):
    header = root / HW_OUTPUT_HEADER
    check(header.is_file() and not header.is_symlink(), "missing versioned hardware output ABI header")
    check(capture(["git", "hash-object", str(header)]).strip() == PLAN["hardwareOutputABI"]["headerGitBlob"],
          "hardware output ABI header Git identity differs")
    if source_header is not None:
        check(source_header.is_file() and sha(source_header) == sha(header),
              "installed hardware output header not from compiled source")
    probe = """
#include <stddef.h>
#include <stdint.h>
#include <mpv/client.h>
#include <mpv/host_hw_output_api.h>
#define SAME_TYPE(fn, type) _Generic(&(fn), type: 1, default: 0)
_Static_assert(MPV_HOST_HW_OUTPUT_ABI_VERSION == 0x00010000u, "hardware output ABI v1");
_Static_assert(sizeof(mpv_host_hw_output_record) == 56, "hardware output record size");
_Static_assert(offsetof(mpv_host_hw_output_record, size) == 0 &&
               offsetof(mpv_host_hw_output_record, abi_version) == 4, "header offsets");
_Static_assert(offsetof(mpv_host_hw_output_record, session_id) == 8 &&
               offsetof(mpv_host_hw_output_record, load_generation) == 16 &&
               offsetof(mpv_host_hw_output_record, surface_generation) == 24 &&
               offsetof(mpv_host_hw_output_record, observation_epoch) == 32 &&
               offsetof(mpv_host_hw_output_record, submit_serial) == 40 &&
               offsetof(mpv_host_hw_output_record, state) == 48 &&
               offsetof(mpv_host_hw_output_record, reserved) == 52, "record offsets");
_Static_assert(MPV_HOST_HW_UNKNOWN == 0 && MPV_HOST_HW_PENDING == 1 &&
               MPV_HOST_HW_HARDWARE == 2 && MPV_HOST_HW_SOFTWARE == 3, "state values");
_Static_assert(MPV_HOST_HW_ATTACH == 1 && MPV_HOST_HW_DETACH == 2 &&
               MPV_HOST_HW_LOAD == 3 && MPV_HOST_HW_SEEK == 4 &&
               MPV_HOST_HW_STOP == 5 && MPV_HOST_HW_RESIZE == 6 &&
               MPV_HOST_HW_CLOSE == 7, "operation values");
_Static_assert(SAME_TYPE(mpv_host_hw_output_control_v1,
               int (*)(struct mpv_handle *, uint32_t, uint64_t, uint64_t, uint64_t, uint64_t)), "control signature");
_Static_assert(SAME_TYPE(mpv_host_hw_output_snapshot_v1,
               int (*)(struct mpv_handle *, mpv_host_hw_output_record *)), "snapshot signature");
"""
    command = [str(ndk / "llvm/bin/clang"), "--target=aarch64-linux-ohos",
               "--sysroot=" + str(ndk / "sysroot"), "-I" + str(root / "include"),
               "-x", "c", "-std=c11", "-Werror", "-fsyntax-only", "-"]
    subprocess.run(command, input=probe, text=True, check=True)
    print("actual ARM64 hardware output observation ABI v1 layout and two signatures compiled; runtime pending")
    return {"abiVersion": HW_OUTPUT_ABI, "header": HW_OUTPUT_HEADER,
            "headerSHA256": sha(header), "exports": sorted(HW_OUTPUT_EXPORTS),
            "recordBytes": 56, "headerGitBlob": PLAN["hardwareOutputABI"]["headerGitBlob"],
            "targetRuntimeVerified": False}


def require_hw_output_exports(name, exports, imports):
    names = {sym.split("@")[0] for sym in exports}
    imported = {sym.split("@")[0] for sym in imports}
    observed = {sym for sym in names if sym.startswith("mpv_host_hw_output_")}
    check(observed == (HW_OUTPUT_EXPORTS if name == "libmpv.so" else set()),
          f"unexpected hardware output observation exports {name}: {sorted(observed)}")
    leaked = {sym for sym in names | imported if sym.startswith("mp_hw_output_") or
              sym in {"vo_ohos_surface_id", "hw_output_current_or_confirmed"}}
    check(not leaked, f"internal hardware output observation ABI leaked {name}: {sorted(leaked)}")
    check(not any(sym.startswith("mpv_host_hw_output_") for sym in imported),
          f"unresolved hardware output observation import: {name}")


def audit_dv_output_header(ndk, root, source_header=None):
    header = root / DV_OUTPUT_HEADER
    check(header.is_file() and not header.is_symlink(), "missing versioned DV output ABI header")
    check(capture(["git", "hash-object", str(header)]).strip() == PLAN["dolbyVisionOutputABI"]["headerGitBlob"],
          "DV output ABI header Git identity differs")
    if source_header is not None:
        check(source_header.is_file() and sha(source_header) == sha(header),
              "installed DV output header not from compiled source")
    probe = """
#include <stddef.h>
#include <stdint.h>
#include <mpv/client.h>
#include <mpv/host_dv_output_api.h>
#define SAME_TYPE(fn, type) _Generic(&(fn), type: 1, default: 0)
_Static_assert(MPV_HOST_DV_OUTPUT_ABI_VERSION == 0x00010000u, "DV output ABI v1");
_Static_assert(sizeof(mpv_host_dv_output_record) == 56, "DV output record size");
_Static_assert(offsetof(mpv_host_dv_output_record, size) == 0 &&
               offsetof(mpv_host_dv_output_record, abi_version) == 4 &&
               offsetof(mpv_host_dv_output_record, session_id) == 8 &&
               offsetof(mpv_host_dv_output_record, load_generation) == 16 &&
               offsetof(mpv_host_dv_output_record, surface_generation) == 24 &&
               offsetof(mpv_host_dv_output_record, observation_epoch) == 32 &&
               offsetof(mpv_host_dv_output_record, submit_serial) == 40 &&
               offsetof(mpv_host_dv_output_record, flags) == 48 &&
               offsetof(mpv_host_dv_output_record, output_range) == 52, "record offsets");
_Static_assert(MPV_HOST_DV_RPU_APPLIED == 1 && MPV_HOST_DV_EL_ATTACHED == 2 &&
               MPV_HOST_DV_FEL_APPLIED == 4 && MPV_HOST_DV_EL_RESIDUAL_INACTIVE == 8, "observation flags");
_Static_assert(MPV_HOST_DV_RANGE_UNKNOWN == 0 && MPV_HOST_DV_RANGE_SDR == 1 &&
               MPV_HOST_DV_RANGE_HDR10 == 2 && MPV_HOST_DV_RANGE_HLG == 3, "range values");
_Static_assert(SAME_TYPE(mpv_host_dv_output_snapshot_v1,
               int (*)(struct mpv_handle *, mpv_host_dv_output_record *)), "snapshot signature");
"""
    command = [str(ndk / "llvm/bin/clang"), "--target=aarch64-linux-ohos",
               "--sysroot=" + str(ndk / "sysroot"), "-I" + str(root / "include"),
               "-x", "c", "-std=c11", "-Werror", "-fsyntax-only", "-"]
    subprocess.run(command, input=probe, text=True, check=True)
    print("actual ARM64 DV output observation ABI v1 layout and signature compiled; runtime pending")
    return {"abiVersion": DV_OUTPUT_ABI, "header": DV_OUTPUT_HEADER,
            "headerSHA256": sha(header), "exports": sorted(DV_OUTPUT_EXPORTS),
            "recordBytes": 56, "headerGitBlob": PLAN["dolbyVisionOutputABI"]["headerGitBlob"],
            "targetRuntimeVerified": False}


def require_dv_output_exports(name, exports, imports):
    names = {sym.split("@")[0] for sym in exports}
    imported = {sym.split("@")[0] for sym in imports}
    observed = {sym for sym in names if sym.startswith("mpv_host_dv_output_")}
    check(observed == (DV_OUTPUT_EXPORTS if name == "libmpv.so" else set()),
          f"unexpected DV output observation exports {name}: {sorted(observed)}")
    leaked = {sym for sym in names | imported if sym.startswith("mp_dv_output_")}
    check(not leaked, f"internal DV output observation ABI leaked {name}: {sorted(leaked)}")
    check(not any(sym.startswith("mpv_host_dv_output_") for sym in imported),
          f"unresolved DV output observation import: {name}")


def runtime_elf(ndk, root):
    result = []
    providers, requires = {}, {}
    for name in sorted(EIGHT):
        p = root / "lib" / name
        dump = capture([str(ndk / "llvm/bin/llvm-readelf"), "-h", "-d", str(p)])
        check(all(re.search(x, dump) for x in
                  (r"Class:\s+ELF64", r"Machine:\s+AArch64", r"Type:\s+DYN", r"Data:.*little endian")), f"wrong ELF {name}")
        check(re.findall(r"\(SONAME\).*?\[([^\]]+)\]", dump) == [name], f"wrong SONAME {name}")
        check(not re.search(r"\((?:RPATH|RUNPATH)\)", dump), f"runtime RPATH forbidden {name}")
        needed = sorted(set(re.findall(r"\(NEEDED\).*?\[([^\]]+)\]", dump)))
        for dep in needed:
            if re.match(r"lib(?:av(?:codec|format|filter|util)|sw(?:scale|resample))\.so\.", dep):
                check(dep in LIBRARIES, f"foreign FFmpeg ABI {name}: {dep}")
            check(not re.search(r"lib(?:smbclient|samba|krb5|talloc|tevent|gnutls|nettle|hogweed|gmp|tasn1|placebo|dovi|shaderc)", dep),
                  f"unexpected private dynamic dependency {name}: {dep}")
        def symbols(mode):
            return {line.split()[0] for line in capture([str(ndk / "llvm/bin/llvm-nm"),
                    "-D", mode, "--format=posix", str(p)]).splitlines() if line.split()}
        exports, imports = symbols("--defined-only"), symbols("--undefined-only")
        require_hw_output_exports(name, exports, imports)
        require_dv_output_exports(name, exports, imports)
        private_perf = sorted(sym for sym in exports | imports if sym.split("@")[0].startswith(("pl_vidall_perf_", "mp_el_", "mp_vidall_el_upload_")))
        check(not private_perf, f"private performance symbols leaked into dynamic ABI: {name}: {private_perf}")
        check(not any(re.search(r"(^|_)smbc_|libsmbclient", sym) for sym in exports | imports), f"Samba API leaked: {name}")
        providers[name] = {sym.replace("@@", "@") for sym in exports}
        requires[name] = {sym.replace("@@", "@") for sym in imports if SYMBOL_VERSION.search(sym)}
        if name == "libmpv.so":
            require_mpv_exports(exports)
            check(any(sym.split("@")[0] == "av_ohcodec_release_buffer" for sym in requires[name]), "MPV lost opaque OHCodec ABI")
            check("libavcodec.so.63" in needed, "MPV did not link new FFmpeg")
            # Vendor extension strings must remain in the actual binary. This
            # proves retained compiled capability checks, not device support.
            code = p.read_bytes()
            check(all(name + b"\0" in code for name in (b"VK_OHOS_native_buffer", b"VK_OHOS_external_memory", b"VK_OHOS_surface")),
                  "OHOS Vulkan native/external/surface extension checks missing")
        result.append({"name": name, "size": p.stat().st_size, "sha256": sha(p), "needed": needed,
                       "exports": sorted(exports), "ffmpegVersionedImports": sorted(requires[name])})
    for row in result:
        available = set().union(*(providers.get(d, set()) for d in row["needed"]))
        check(not (requires[row["name"]] - available), f"unresolved FFmpeg imports: {row['name']}")
    return result


def package(out, phase, sdk, installed, plprefix):
    ndk = phase / "sdk"
    target = out / "combined"
    shutil.copytree(sdk, target)
    base_manifest = json.loads((target / "manifest.json").read_text())
    (target / "manifest.json").unlink()
    shutil.copyfile(installed / "lib/libmpv.so", target / "lib/libmpv.so")
    # Compiler-selected target runtime from this exact SDK overlay.
    runtime = Path(capture([str(ndk / "llvm/bin/clang++"), "--target=aarch64-linux-ohos",
                            "--sysroot=" + str(ndk / "sysroot"), "-print-file-name=libc++_shared.so"]).strip()).resolve()
    check(runtime.is_file() and runtime.is_relative_to(ndk), "libc++ not selected from same target SDK")
    overlay = json.loads((phase / "target-overlay/target-sdk.json").read_text())
    check(any(row["sha256"] == sha(runtime) and row["path"].endswith("libc++_shared.so") for row in overlay["files"]),
          "libc++ bytes not bound to locked target overlay")
    shutil.copyfile(runtime, target / "lib/libc++_shared.so")
    shutil.copytree(installed / "include/mpv", target / "include/mpv")
    host_recovery = audit_host_recovery_header(ndk, target, out / "sources/mpv/common/host_recovery_api.h")
    hw_output = audit_hw_output_header(ndk, target, out / "sources/mpv/common/host_hw_output_api.h")
    dv_output = audit_dv_output_header(ndk, target, out / "sources/mpv/common/host_dv_output_api.h")
    pc = installed / "lib/pkgconfig/mpv.pc"
    check(pc.is_file(), "MPV pkg-config missing")
    rawpc = pc.read_text()
    relocated_pc = rawpc.replace("prefix=/opt/vidall-player", "prefix=${pcfiledir}/../..").replace(
        "/opt/vidall-player/", "${prefix}/")
    check("/opt/vidall-player" not in relocated_pc, "unrelocated MPV pkg-config path")
    # Shared-only libmpv: private static dependencies were linked into the
    # library, not distributed as linkable archives. Preserve raw producer PC
    # in evidence; advertise the public shared interface only.
    relocated_pc = "\n".join(line for line in relocated_pc.splitlines()
                             if not line.startswith(("Requires.private:", "Libs.private:"))) + "\n"
    (target / "lib/pkgconfig/mpv.pc").write_text(relocated_pc)
    audit_mpv_pc(target)
    # libplacebo remains static; preserve headers and actual static link proof as evidence.
    shutil.copytree(plprefix / "include/libplacebo", target / "include/libplacebo")
    evidence = target / "evidence"
    (evidence / "mpv-original.pc").write_text(rawpc)
    for rel in ("source-binding.json", "dependency-staging.json", "combined-commands.json", "mpv-link.map", "static-link-binding.json",
                "historical-host-recovery-static-validation.json"):
        shutil.copyfile(out / rel, evidence / rel)
    for rel in ("platform-binding.json", "dependency-object-binding.json", "source-package/source-final.json",
                "locks/tools-before.json", "target-overlay/target-sdk.json"):
        shutil.copyfile(phase / rel, evidence / Path(rel).name)
    for src, name in ((out / "mpv-build/config.h", "mpv-config.h"),
                      (plprefix / "include/libplacebo/config.h", "libplacebo-config.h")):
        shutil.copyfile(src, evidence / name)
    shutil.copyfile(HERE / "combined-sources.lock.json", evidence / "combined-sources.lock.json")
    shutil.copyfile(HERE / "combined.py", evidence / "combined.py")
    # Record native source licenses, including component submodules. Exact complete
    # licensing review remains a separate formal-release gate.
    for project in ("mpv", "libplacebo"):
        license_dir = target / "licenses" / project
        license_dir.mkdir()
        for f in (out / "sources" / project).iterdir():
            if f.is_file() and f.name.startswith(("LICENSE", "COPYING", "Copyright", "COPYRIGHT")):
                shutil.copyfile(f, license_dir / f.name)
        check(any(license_dir.iterdir()), f"missing {project} license files")
    source_root = phase / "source-package/source"
    for folder in [source_root / n for n in ("libass", "dovi", "fontconfig", "freetype", "fribidi",
                        "harfbuzz", "lcms2", "lua", "shaderc", "xml2")] + [out / "sources/libplacebo" / row["path"] for row in PLAN["submodules"]]:
        if not folder.is_dir():
            continue
        relbase = folder.relative_to(source_root) if folder.is_relative_to(source_root) else folder.relative_to(out / "sources")
        for path in folder.rglob("*"):
            if path.is_file() and not path.is_symlink() and re.match(r"^(?:LICENSE|COPYING|COPYRIGHT|Copyright|License|NOTICE)(?:[._-].*|$)", path.name):
                dest = target / "licenses/native-source" / relbase / path.relative_to(folder)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, dest)
    save(evidence / "COMBINED-ELF-REPORT.json", runtime_elf(ndk, target))
    check({p.name for p in (target / "lib").iterdir() if p.is_file() and ".so" in p.name} == EIGHT,
          "wrong runtime closure")
    check(not any(p.is_symlink() for p in target.rglob("*")), "candidate must have only regular files")
    files = inventory(target)
    save(target / "manifest.json", {
        "schemaVersion": 1, "id": PLAN["output"]["id"], "producer": "ohos_ijkplayer",
        "producerCommit": base_manifest["producerCommit"], "targetAbi": "arm64-v8a",
        "formalArtifactAllowed": False, "targetRuntimeVerified": False, "diagnosticInjection": False,
        "source": {**base_manifest["source"], "mpvCommit": PLAN["mpv"]["commit"],
                   "libplaceboCommit": PLAN["libplacebo"]["commit"], "patchCommit": PLAN["patchRepo"]["commit"]},
        "abi": base_manifest["abi"], "ffmpegSdkManifestSHA256": sha(sdk / "manifest.json"),
        "hostRecovery": host_recovery,
        "hardwareOutputObservation": hw_output,
        "dolbyVisionOutputObservation": dv_output,
        "libraries": [r for r in files if r["path"] in {f"lib/{name}" for name in EIGHT}],
        "files": files, "deviceAcceptanceStatus": "pending", "historicalToolchainIdentityProven": False,
        "completeSupplyChainCertification": False,
    })
    print("combined candidate", target, "manifest SHA256:", sha(target / "manifest.json"))
    return target


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--phase18-root", type=Path, required=True)
    p.add_argument("--ffmpeg-git", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--jobs", type=int, default=4)
    a = p.parse_args()
    phase, out = a.phase18_root.resolve(), a.output.resolve()
    check(not out.exists() and not out.is_relative_to(HERE.parents[1]), "fresh external output required")
    check(a.jobs > 0, "jobs must be positive")
    check_sha(phase / "sources.tar.gz", PLAN["phase18"]["sourceBundleSHA256"])
    check_sha(phase / "target-sdk.tar.gz", PLAN["phase18"]["targetOverlaySHA256"])
    check_sha(phase / "linux-sdk.tar.gz", PLAN["phase18"]["hostNdkSHA256"])
    out.mkdir(parents=True)
    src = sources(out)
    run_log([sys.executable, "-B", str(HERE / "build.py"), "--ffmpeg-git", str(a.ffmpeg_git.resolve()),
             "--ndk", str(phase / "sdk"), "--output", str(out / "ffmpeg"), "--jobs", str(a.jobs)],
            out / "ffmpeg-build.log")
    sdk = out / "ffmpeg/sdk"
    run([sys.executable, "-B", str(HERE / "verify-sdk.py"), "--sdk", str(sdk),
         "--manifest-sha256", sha(sdk / "manifest.json"), "--ndk", str(phase / "sdk"),
         "--producer-commit", capture(["git", "-C", str(HERE.parents[1]), "rev-parse", "HEAD"]).strip()])
    installed, plprefix = build_mpv(out, phase, src, sdk, a.jobs)
    package(out, phase, sdk, installed, plprefix)


if __name__ == "__main__":
    main()
