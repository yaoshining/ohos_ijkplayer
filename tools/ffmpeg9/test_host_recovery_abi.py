"""Regression for the exact missing preserve-host ABI that blocked the TV."""
import unittest

from combined import HOST_RECOVERY, TERMINAL, LEGACY_PUBLIC_API, require_mpv_exports


class HostRecoveryABI(unittest.TestCase):
    def test_terminal_only_is_not_preserve_host(self):
        with self.assertRaisesRegex(ValueError, "preserve-host/terminal.*mpv_host"):
            require_mpv_exports(LEGACY_PUBLIC_API - HOST_RECOVERY)

    def test_all_six_recovery_functions_are_required(self):
        for missing in HOST_RECOVERY:
            with self.subTest(missing=missing):
                with self.assertRaisesRegex(ValueError, missing):
                    require_mpv_exports(LEGACY_PUBLIC_API - {missing})

    def test_complete_terminal_and_recovery_dynamic_exports(self):
        require_mpv_exports(LEGACY_PUBLIC_API | {"mpv_new_public_feature"})
        require_mpv_exports({name + "@@TEST" for name in LEGACY_PUBLIC_API})

    def test_existing_public_api_cannot_disappear(self):
        with self.assertRaisesRegex(ValueError, "mpv_load_config_file"):
            require_mpv_exports(LEGACY_PUBLIC_API - {"mpv_load_config_file"})

    def test_internal_recovery_symbol_cannot_escape(self):
        with self.assertRaisesRegex(ValueError, "internal recovery ABI leaked"):
            require_mpv_exports(LEGACY_PUBLIC_API | {"mp_host_audio_begin"})


if __name__ == "__main__":
    unittest.main()
