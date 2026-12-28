"""ABI name policy unit tests; real target ELF and header are separate hard gates."""
import unittest
from combined import HW_OUTPUT_EXPORTS, require_hw_output_exports

class HardwareOutputExports(unittest.TestCase):
    def test_exact_two(self):
        require_hw_output_exports("libmpv.so", HW_OUTPUT_EXPORTS | {"mpv_create"}, set())
        require_hw_output_exports("libavcodec.so.63", {"avcodec_send_packet"}, set())

    def test_missing_or_extra_version(self):
        for exports in (set(), {"mpv_host_hw_output_control_v1"},
                        HW_OUTPUT_EXPORTS | {"mpv_host_hw_output_snapshot_v2"}):
            with self.assertRaises(ValueError):
                require_hw_output_exports("libmpv.so", exports, set())

    def test_private_and_unresolved_import(self):
        for name, exports, imports in (
            ("libmpv.so", HW_OUTPUT_EXPORTS | {"mp_hw_output_commit"}, set()),
            ("libmpv.so", HW_OUTPUT_EXPORTS, {"mp_hw_output_admit"}),
            ("libmpv.so", HW_OUTPUT_EXPORTS | {"vo_ohos_surface_id"}, set()),
            ("libmpv.so", HW_OUTPUT_EXPORTS, {"mpv_host_hw_output_snapshot_v1"}),
            ("libavcodec.so.63", HW_OUTPUT_EXPORTS, set()),
        ):
            with self.assertRaises(ValueError):
                require_hw_output_exports(name, exports, imports)
