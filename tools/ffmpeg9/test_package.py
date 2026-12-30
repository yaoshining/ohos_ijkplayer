"""Packaging contract fixtures only; native ELF audit is a separate CI gate."""
import os
import copy
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from build import audit_tls_peer_pin_contract, clean_env, canonicalize_runtime, relocate_pkgconfig, audit_pkgconfig, LOCK, LIBRARIES


class TlsPeerPinContract(unittest.TestCase):
    def test_json_types_are_exact(self):
        source = {"tlsPeerPin": copy.deepcopy(LOCK["tlsPeerPin"]), "httpsIgnoreScope": copy.deepcopy(LOCK["httpsIgnoreScope"])}
        audit_tls_peer_pin_contract(source)
        for version in (True, 1.0, "1", 2, None):
            source["tlsPeerPin"]["version"] = version
            with self.assertRaises(ValueError):
                audit_tls_peer_pin_contract(source)
        source["tlsPeerPin"] = copy.deepcopy(LOCK["tlsPeerPin"])
        source["httpsIgnoreScope"]["version"] = 2
        with self.assertRaises(ValueError):
            audit_tls_peer_pin_contract(source)
        source["httpsIgnoreScope"] = copy.deepcopy(LOCK["httpsIgnoreScope"])
        source["tlsPeerPin"]["unexpected"] = True
        with self.assertRaises(ValueError):
            audit_tls_peer_pin_contract(source)


class EnvironmentIsolation(unittest.TestCase):
    def test_stale_ndk_paths_cannot_override_explicit_ndk(self):
        inherited = {"OHOS_LLVM_BIN": "/stale/llvm/bin", "OHOS_SYSROOT": "/stale/sysroot",
                     "PATH": "/usr/bin", "HOME": "/home/fixture"}
        with patch.dict(os.environ, inherited, clear=True):
            self.assertEqual(clean_env(), {"PATH": "/usr/bin", "HOME": "/home/fixture"})
            self.assertEqual(dict(os.environ), inherited)


class CandidatePackaging(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.lib = self.root / "lib"
        (self.lib / "pkgconfig").mkdir(parents=True)
        (self.root / "include").mkdir()
        for library, version in LOCK["abi"].items():
            major = f"{library}.so.{version[0]}"
            full = f"{library}.so." + ".".join(map(str, version))
            (self.lib / full).write_bytes(full.encode())
            (self.lib / major).symlink_to(full)
            (self.lib / (library + ".so")).symlink_to(major)
            (self.lib / "pkgconfig" / (library + ".pc")).write_text(
                "prefix=/opt/ohos-ffmpeg9\nlibdir=/opt/ohos-ffmpeg9/lib\nincludedir=/opt/ohos-ffmpeg9/include\n"
                f"Name: {library}\nDescription: SDK test fixture\nVersion: {'.'.join(map(str, version))}\n"
                f"Libs: -L${{libdir}} -l{library[3:]}\nCflags: -I${{includedir}}\n"
            )

    def tearDown(self):
        self.temp.cleanup()

    def test_regular_soname_only(self):
        canonicalize_runtime(self.root)
        actual = {p.name for p in self.lib.glob("*.so*")}
        self.assertEqual(actual, LIBRARIES)
        for library, version in LOCK["abi"].items():
            file = self.lib / f"{library}.so.{version[0]}"
            self.assertFalse(file.is_symlink())
            self.assertEqual(file.read_bytes(), (f"{library}.so." + ".".join(map(str, version))).encode())
        relocate_pkgconfig(self.root)
        audit_pkgconfig(self.root)
        for library, version in LOCK["abi"].items():
            pc = (self.lib / "pkgconfig" / (library + ".pc")).read_text()
            self.assertIn("prefix=${pcfiledir}/../..", pc)
            self.assertIn("includedir=${prefix}/include", pc)
            self.assertIn("libdir=${prefix}/lib", pc)
            self.assertNotIn("/opt/ohos-ffmpeg9", pc)
            self.assertIn(f"-l:{library}.so.{version[0]}", pc)

    def test_wrong_include_path_is_rejected(self):
        canonicalize_runtime(self.root)
        relocate_pkgconfig(self.root)
        path = self.lib / 'pkgconfig/libavutil.pc'
        path.write_text(path.read_text().replace('includedir=${prefix}/include', 'includedir=/opt/missing'))
        with self.assertRaises(ValueError):
            audit_pkgconfig(self.root)

    def test_foreign_version_is_rejected(self):
        (self.lib / "libavcodec.so.62").write_bytes(b"legacy")
        with self.assertRaises(ValueError):
            canonicalize_runtime(self.root)

    def test_different_alias_bytes_are_rejected(self):
        fake = self.lib / "libavcodec.so"
        fake.unlink()
        fake.write_bytes(b"not canonical")
        with self.assertRaises(ValueError):
            canonicalize_runtime(self.root)


if __name__ == "__main__":
    unittest.main()
