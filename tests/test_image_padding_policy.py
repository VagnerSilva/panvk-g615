#!/usr/bin/env python3
"""Regression checks for interleaved-64K mipmap padding policy."""

from pathlib import Path
import os
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "patches/csf-v11/265-avoid-interleaved-64k-mip-padding.patch"


def minify(value, levels=1):
    return max(1, value >> levels)


def astc_64k_padding(width, height, mip_count):
    packed = 0
    tiled = 0
    for level in range(mip_count):
        mip_width = minify(width, level)
        mip_height = minify(height, level)
        packed += ((mip_width + 3) // 4) * ((mip_height + 3) // 4) * 16
        tiled += (
            (mip_width + 255) // 256
        ) * ((mip_height + 255) // 256) * 65536
    return packed, tiled


def modifier_is_optimal(packed, tiled):
    if packed > (1 << 64) - 1 - 65536:
        return True
    exceeds_4x = (
        packed <= ((1 << 64) - 1) // 4
        and tiled > 4 * packed
    )
    exceeds_64k_padding = tiled > packed + 65536
    return not (exceeds_4x or exceeds_64k_padding)


class ImagePaddingPolicyTests(unittest.TestCase):
    def test_patch_is_strictly_applicable_after_patch_264(self):
        self.assertTrue(PATCH.is_file())
        mesa = Path(
            os.environ.get(
                "PANVK_PRE_265_MESA",
                ROOT / "work/faux-hwc-perm-20261207/mesa",
            )
        )
        if not mesa.is_dir():
            self.skipTest(f"pre-265 Mesa tree not present: {mesa}")
        result = subprocess.run(
            ["git", "-C", str(mesa), "apply", "--check",
             "--whitespace=error", "-v", str(PATCH)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotRegex(
            result.stdout + result.stderr, r"(?i)\boffset\b|\bfuzz\b",
            "patch 265 must apply at its declared hunk positions",
        )

    def test_faux_256_astc_mip_chain_exceeds_bounded_padding(self):
        packed, tiled = astc_64k_padding(256, 256, 9)
        self.assertEqual(packed, 87408)
        self.assertEqual(tiled, 589824)
        self.assertGreater(tiled, max(4 * packed, packed + 65536))
        self.assertFalse(modifier_is_optimal(packed, tiled))

    def test_absolute_padding_limit_rejects_reported_allocation(self):
        packed = 349632
        tiled = 589824
        self.assertFalse(modifier_is_optimal(packed, tiled))

    def test_tolerated_small_and_large_astc_chains_stay_optimal(self):
        for width, height, mips in ((16, 16, 1), (512, 512, 10)):
            with self.subTest(size=(width, height, mips)):
                packed, tiled = astc_64k_padding(width, height, mips)
                self.assertLessEqual(tiled, max(4 * packed, packed + 65536))

    def test_patch_uses_complete_mipmap_chain_in_modifier_policy(self):
        text = PATCH.read_text()
        self.assertIn("level < iprops->nr_slices", text)
        self.assertIn("packed_size_B", text)
        self.assertIn("tiled_size_B", text)
        self.assertIn("packed_size_B <= UINT64_MAX / 4", text)
        self.assertIn("packed_size_B <= UINT64_MAX - 65536", text)
        self.assertIn("return PAN_MOD_NOT_OPTIMAL", text)

    def test_modifier_policy_handles_uint64_boundaries(self):
        uint64_max = (1 << 64) - 1
        self.assertTrue(modifier_is_optimal(uint64_max, uint64_max))
        self.assertTrue(modifier_is_optimal(uint64_max - 65535, uint64_max))
        self.assertFalse(modifier_is_optimal(87408, 589824))


if __name__ == "__main__":
    unittest.main()
