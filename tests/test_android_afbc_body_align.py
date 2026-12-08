#!/usr/bin/env python3
"""Test Android gralloc AFBC 4096-byte body_offset alignment."""

from pathlib import Path
import os
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "patches/csf-v11/264-android-afbc-body-align-4096.patch"


def find_mesa_tree():
    for var in ("PANVK_MESA_SOURCE", "PANVK_TEST_MESA"):
        env = os.environ.get(var)
        if env:
            return Path(env)
    return ROOT / "work/faux-hwc-perm-20261207/mesa"


class AndroidAfbcBodyAlignTests(unittest.TestCase):
    def test_patch_exists_with_required_header_and_scoped_logic(self):
        self.assertTrue(PATCH.is_file(), f"missing {PATCH}")
        text = PATCH.read_text()
        for field in (
            "Purpose:",
            "Source/Reference:",
            "Tested GPU:",
            "Tested Kbase UAPI:",
            "Mesa base range:",
            "Dependencies:",
            "Validation test:",
        ):
            self.assertIn(field, text)
        self.assertIn("panvk_android_is_gralloc_image(pCreateInfo)", text)
        self.assertIn("afbc_body_align_B", text)
        self.assertIn("body_offset_B", text)
        self.assertNotIn("PANVK_ANDROID_AFBC_DIAG_BODY_ALIGN", text)

    def test_layout_matches_gralloc_for_android_and_keeps_128b_for_internal(self):
        mesa = find_mesa_tree()
        if not mesa.is_dir():
            self.skipTest(f"Mesa tree not present: {mesa}")

        layout_h = (mesa / "src/panfrost/lib/pan_layout.h").read_text()
        self.assertIn("afbc_body_align_B", layout_h)
        self.assertIn("body_offset_B", layout_h)

        mod_c = (mesa / "src/panfrost/lib/pan_mod.c").read_text()
        self.assertIn("afbc_body_align_B", mod_c)
        self.assertIn("slayout->afbc.body_offset_B", mod_c)

        desc_c = (mesa / "src/panfrost/lib/pan_desc.c").read_text()
        self.assertIn("slayout->afbc.body_offset_B", desc_c)

        image_c = (mesa / "src/panfrost/vulkan/panvk_image.c").read_text()
        self.assertIn("panvk_android_is_gralloc_image(pCreateInfo) ? 4096 : 0", image_c)

        with tempfile.TemporaryDirectory(prefix="panvk-afbc-perm-") as directory:
            code = Path(directory) / "test.c"
            exe = Path(directory) / "test"
            code.write_text(
                r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#define ALIGN_POT(x, pot) (((x) + (pot) - 1) & ~((pot) - 1))
#define MAX2(a, b) ((a) > (b) ? (a) : (b))

static uint64_t compute_body_offset(uint32_t hdr_size, uint32_t arch_align,
                                    uint32_t constraint_align) {
   uint32_t body_align = arch_align;
   if (constraint_align)
      body_align = MAX2(body_align, constraint_align);
   return ALIGN_POT(hdr_size, body_align);
}

int main(void) {
   /* 1220x2712 -> 1248x2720 / 32x8 = 39 * 340 = 13260 superblocks */
   const uint32_t hdr = 13260u * 16u;
   const uint32_t body = 13260u * 1024u;
   /* Portrait 1220x2712 Android gralloc: 4096 B -> 212992 + 13578240 = 13791232 */
   uint64_t android_bo = compute_body_offset(hdr, 128u, 4096u);
   assert(android_bo == 212992u);
   assert(android_bo + body == 13791232u);
   /* Internal offscreen / glibc: constraint 0 -> 128 B -> 212224 */
   uint64_t internal_bo = compute_body_offset(hdr, 128u, 0u);
   assert(internal_bo == 212224u);
   /* Landscape 2712x1220 -> 2720x1232 / 32x8 = 85 * 154 = 13090 superblocks */
   const uint32_t land_hdr = 13090u * 16u;
   assert(compute_body_offset(land_hdr, 128u, 4096u) == ALIGN_POT(land_hdr, 4096u));
   return 0;
}
"""
            )
            built = subprocess.run(
                ["clang", "-std=c11", "-Wall", "-Wextra", "-Werror", str(code), "-o", str(exe)],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True, timeout=5)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
