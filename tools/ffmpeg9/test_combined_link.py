"""Actual link trace parser regression fixtures; not target linker evidence."""
from pathlib import Path
import tempfile
import unittest

from combined import ARCHIVES, audit_static_link


class LinkBinding(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.deps = self.root / "deps"
        self.lp = self.root / "libplacebo-install"
        self.build = self.root / "mpv-build"
        self.build.mkdir()
        for p in (self.deps, self.lp):
            (p / "lib/pkgconfig").mkdir(parents=True)
        self.paths = {}
        for name in ARCHIVES | {"libplacebo.a"}:
            parent = self.lp if name == "libplacebo.a" else self.deps
            p = parent / "lib" / name
            p.write_bytes(name.encode())
            # Actual previous trace from pkg-config contains the traversal.
            self.paths[name] = str(parent / "lib/pkgconfig/../../lib" / name)
        self.trace = self.root / "mpv-1.log"
        self.map = self.root / "mpv-link.map"
        self.write_logs()

    def tearDown(self):
        self.tmp.cleanup()

    def write_logs(self):
        self.trace.write_text("[258/258] clang -shared -o libmpv.so -Wl,--no-undefined " +
                              " ".join(self.paths.values()) + "\n" +
                              "\n".join(f"{path}(selected.o)" for path in self.paths.values()) + "\n")
        self.map.write_text("\n".join(f"  0000 0000 4 1 {path}(selected.o):(.text)" for
                                     path in self.paths.values()) + "\n")

    def verify(self):
        return audit_static_link(self.build, self.deps, self.lp, self.trace, self.map)

    def test_linker_path_traversal_is_resolved(self):
        rows = self.verify()["archives"]
        self.assertEqual(len(rows), 11)
        self.assertTrue(all(row["confirmedMembers"] == 1 for row in rows))
        font = next(row for row in rows if row["name"] == "libfontconfig.a")
        self.assertEqual(font["path"], str(self.deps / "lib/libfontconfig.a"))

    def test_wrong_physical_same_name_rejected(self):
        wrong = self.root / "wrong/libfontconfig.a"
        wrong.parent.mkdir()
        wrong.write_bytes(b"unexpected")
        self.paths["libfontconfig.a"] = str(wrong)
        self.write_logs()
        with self.assertRaises(ValueError):
            self.verify()

    def test_staged_only_archive_rejected(self):
        self.map.write_text(self.map.read_text().replace(
            next(x for x in self.map.read_text().splitlines() if "libfontconfig.a" in x), ""))
        with self.assertRaises(ValueError):
            self.verify()


if __name__ == "__main__":
    unittest.main()
