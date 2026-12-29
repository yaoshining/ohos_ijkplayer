"""Strict DV ABI names; real ARM64 ELF/layout are independent package gates."""
import unittest
from combined import DV_OUTPUT_EXPORTS, require_dv_output_exports

class DolbyVisionOutputExports(unittest.TestCase):
    def test_exact_one(self):
        require_dv_output_exports("libmpv.so", DV_OUTPUT_EXPORTS | {"mpv_create"}, set())
        require_dv_output_exports("libavcodec.so.63", {"avcodec_send_packet"}, set())
        require_dv_output_exports("libmpv.so", {"mpv_host_dv_output_snapshot_v1@@MPV"}, set())

    def test_missing_extra_wrong_library(self):
        for library, exports in (
            ("libmpv.so", set()),
            ("libmpv.so", DV_OUTPUT_EXPORTS | {"mpv_host_dv_output_snapshot_v2"}),
            ("libavcodec.so.63", DV_OUTPUT_EXPORTS),
        ):
            with self.assertRaises(ValueError):
                require_dv_output_exports(library, exports, set())

    def test_private_unresolved(self):
        for library, exports, imports in (
            ("libmpv.so", DV_OUTPUT_EXPORTS | {"mp_dv_output_commit"}, set()),
            ("libmpv.so", DV_OUTPUT_EXPORTS, {"mp_dv_output_snapshot"}),
            ("libmpv.so", DV_OUTPUT_EXPORTS, DV_OUTPUT_EXPORTS),
            ("libavformat.so.63", set(), {"mp_dv_output_commit"}),
            ("libc++_shared.so", set(), DV_OUTPUT_EXPORTS),
        ):
            with self.assertRaises(ValueError):
                require_dv_output_exports(library, exports, imports)
