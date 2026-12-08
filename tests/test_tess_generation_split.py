import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "patches/csf-v11/267-split-small-tess-generation.patch"


class TessGenerationSplitTests(unittest.TestCase):
    def setUp(self):
        self.text = PATCH.read_text()

    def test_patch_metadata_describes_isolated_improvement(self):
        required = (
            "Purpose:",
            "Source/Reference:",
            "Tested GPU:",
            "Tested Kbase UAPI:",
            "Mesa base range:",
            "Dependencies:",
            "Validation:",
            "Validation test:",
        )
        for field in required:
            self.assertIn(field, self.text)
        self.assertIn("Faux full-run equivalent remained WARN", self.text)

    def test_fused_generation_is_opt_in_by_default(self):
        self.assertIn(
            'debug_get_num_option("PANVK_TESS_FUSE_GEN_MAX", 0)', self.text
        )
        self.assertIn("(default 0, fused generation disabled)", self.text)

    def test_direct_patch_count_is_wide_and_safely_narrowed(self):
        self.assertIn("const uint64_t direct_patches =", self.text)
        self.assertIn(
            "(uint64_t)(draw->vertex.count / ps) * draw->instance.count",
            self.text,
        )
        self.assertIn("direct_patches <= max_patches", self.text)
        self.assertIn("? (uint32_t)direct_patches", self.text)
        self.assertIn("DIV_ROUND_UP(tess_patches, 64)", self.text)

    def test_existing_empty_draw_and_dispatch_waits_are_not_changed(self):
        self.assertNotIn("-   if (!indirect &&", self.text)
        self.assertNotIn("-         cs_wait_slots(b", self.text)
        self.assertNotIn("-            panlib_tess_gen", self.text)
        self.assertNotIn("-         panlib_tess_gen", self.text)
        self.assertIn("bool fuse_gen = fuse", self.text)

    def test_patch_count_and_grid_edges(self):
        with tempfile.TemporaryDirectory(prefix="panvk-tess-split-") as temp:
            source = Path(temp) / "test.c"
            binary = Path(temp) / "test"
            source.write_text(
                r"""
#include <assert.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>

#define MIN2(a, b) ((a) < (b) ? (a) : (b))
#define DIV_ROUND_UP(x, d) (((x) + (d) - 1) / (d))

static uint64_t
direct_patches(uint32_t vertices, uint32_t instances, uint32_t ps)
{
   return (uint64_t)(vertices / ps) * instances;
}

static uint32_t
tess_patches(bool indirect, uint64_t patches, uint32_t max_patches)
{
   return !indirect && patches <= max_patches
      ? (uint32_t)patches
      : max_patches;
}

static bool
empty_direct_draw(uint32_t vertices, uint32_t instances, uint32_t ps)
{
   return vertices < ps || instances == 0;
}

int
main(void)
{
   assert(!empty_direct_draw(60, 1, 3));
   assert(empty_direct_draw(2, 1, 3));
   assert(empty_direct_draw(60, 0, 3));
   assert(direct_patches(60, 1, 3) == 20);
   assert(direct_patches(UINT32_MAX, UINT32_MAX, 1) <= UINT64_MAX);
   assert(tess_patches(false, 20, 507) == 20);
   assert(tess_patches(false, 508, 507) == 507);
   assert(tess_patches(true, UINT64_MAX, 507) == 507);
   assert(DIV_ROUND_UP(tess_patches(false, 20, 507), 64) == 1);
   assert(DIV_ROUND_UP(tess_patches(false, 65, 507), 64) == 2);
   return 0;
}
"""
            )
            result = subprocess.run(
                ["cc", "-std=gnu11", "-Wall", "-Werror", str(source), "-o", str(binary)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            subprocess.run([str(binary)], check=True)


if __name__ == "__main__":
    unittest.main()
