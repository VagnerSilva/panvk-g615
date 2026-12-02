import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PATCH_245 = ROOT / "patches/csf-v11/245-depth-bounds-no-db-fs-variant.patch"
PATCH_246 = ROOT / "patches/csf-v11/246-wsi-android-fence-and-x11-sw-cached.patch"
PATCH_247 = ROOT / "patches/csf-v11/247-csf-fs-idle-clean.patch"
PATCH_248 = ROOT / "patches/csf-v11/248-kraid-nir-sink-and-live-use-schedule.patch"
PATCH_249 = ROOT / "patches/csf-v11/249-kbase-eager-heap-term-and-smaller-tess-arena.patch"
PATCH_250 = ROOT / "patches/csf-v11/250-per-instance-attrib-vertex-frequency.patch"


def run_c(source: str) -> None:
    with tempfile.TemporaryDirectory(prefix="panvk-g615-patch-test-") as temp:
        code = Path(temp) / "test.c"
        binary = Path(temp) / "test"
        code.write_text(source)
        res = subprocess.run(
            ["cc", "-std=gnu11", "-Wall", "-Werror", str(code), "-o", str(binary)],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise AssertionError(res.stdout + res.stderr)
        subprocess.run([str(binary)], check=True)


class G615Patches245To250Tests(unittest.TestCase):
    def test_patch_headers_present(self):
        required = (
            "Purpose:",
            "Source/Reference:",
            "Tested GPU:",
            "Tested Kbase UAPI:",
            "Mesa base range:",
            "Dependencies:",
            "Validation test:",
        )
        for patch in (PATCH_245, PATCH_246, PATCH_247, PATCH_248, PATCH_249, PATCH_250):
            self.assertTrue(patch.is_file(), f"Missing patch {patch}")
            text = patch.read_text()
            for field in required:
                self.assertIn(field, text, f"{patch.name} missing header {field}")

    def test_245_no_db_fs_variant_and_option(self):
        text = PATCH_245.read_text()
        self.assertIn('DEBUG_GET_ONCE_BOOL_OPTION(panvk_db_alt, "PANVK_DB_ALT", true)', text)
        self.assertIn("PANVK_FS_VARIANT_NO_DB", text)

    def test_246_wsi_android_fence_and_x11_sw_cached(self):
        text = PATCH_246.read_text()
        self.assertIn("panvk_android_present_fence", text)
        self.assertIn('DEBUG_GET_ONCE_BOOL_OPTION(panvk_wsi_sw_cached, "PANVK_WSI_SW_CACHED", true)', text)
        self.assertIn("panvk_wsi_sw_defer_reply", text)

    def test_247_csf_fs_idle_clean_option_and_state(self):
        text = PATCH_247.read_text()
        self.assertIn("panvk_csf_fs_idle_clean", text)
        self.assertIn("PANVK_CSF_FS_IDLE_CLEAN", text)

    def test_248_kraid_nir_sink_and_schedule(self):
        text = PATCH_248.read_text()
        self.assertIn('DEBUG_GET_ONCE_BOOL_OPTION(pan_kraid_nir_sink, "PANVK_KRAID_NIR_SINK", true)', text)
        self.assertIn("nir_opt_sink", text)
        self.assertIn("schedule.rs", text)

    def test_249_eager_heap_term_once_and_tess_only_8mib(self):
        text = PATCH_249.read_text()
        # No function-local static data race; uses Mesa thread-once debug option.
        self.assertNotIn("static int eager_term", text)
        self.assertIn(
            'DEBUG_GET_ONCE_BOOL_OPTION(kbase_heap_eager_term, "PANVK_KBASE_HEAP_EAGER_TERM",',
            text,
        )
        self.assertIn("debug_get_option_kbase_heap_eager_term()", text)

        # General prerast 32 MiB / 64 MiB must remain untouched; only tessellation shrinks to 8 MiB / 72 MiB.
        self.assertNotIn("-#define PANVK_GPU_PRERAST_VS_REGION_END", text)
        self.assertNotIn("-#define PANVK_GPU_PRERAST_ARENA_SIZE", text)
        self.assertIn("#define PANVK_GPU_PRERAST_TESS_VS_REGION_END (8ull * 1024 * 1024)", text)
        self.assertIn("#define PANVK_GPU_PRERAST_TESS_ARENA_SIZE (72ull * 1024 * 1024)", text)
        self.assertIn("panvk_gpu_prerast_record_capacity_for(", text)
        self.assertIn("is_tess_arena", text)

        run_c(
            r"""
#include <assert.h>
#include <stdint.h>

#define MIN2(a, b) ((a) < (b) ? (a) : (b))
#define ALIGN_POT(x, a) (((x) + (a) - 1) & ~((uint64_t)(a) - 1))

#define PANVK_GPU_PRERAST_VS_REGION_END (32ull * 1024 * 1024)
#define PANVK_GPU_PRERAST_ARENA_SIZE (64ull * 1024 * 1024)
#define PANVK_GPU_PRERAST_MAX_INVOCATIONS (65536u)
#define PANVK_GPU_PRERAST_POLY_INDICES_PER_PRIM 6
#define PANVK_GPU_PRERAST_INDEX_OFFSET 4096
#define PANVK_GPU_PRERAST_POLY_INDEX_OFFSET \
   (PANVK_GPU_PRERAST_INDEX_OFFSET + PANVK_GPU_PRERAST_MAX_INVOCATIONS * 4)
#define PANVK_GPU_PRERAST_RECORD_OFFSET \
   (PANVK_GPU_PRERAST_POLY_INDEX_OFFSET + \
    PANVK_GPU_PRERAST_MAX_INVOCATIONS * PANVK_GPU_PRERAST_POLY_INDICES_PER_PRIM * 4)

#define PANVK_GPU_PRERAST_TESS_VS_REGION_END (8ull * 1024 * 1024)
#define PANVK_GPU_PRERAST_TESS_ARENA_SIZE (72ull * 1024 * 1024)
#define PANVK_GPU_PRERAST_TESS_DATA_OFFSET PANVK_GPU_PRERAST_TESS_VS_REGION_END

static inline uint32_t
record_capacity_for(uint64_t vs_region_end, uint32_t record_stride)
{
   uint64_t cap = record_stride
      ? (vs_region_end - PANVK_GPU_PRERAST_RECORD_OFFSET) / record_stride
      : 0;
   return MIN2(cap, PANVK_GPU_PRERAST_MAX_INVOCATIONS);
}

int main(void)
{
   /* Post-VS capacity preserved: 32 MiB for prerast, 64 MiB for tessellation */
   assert(PANVK_GPU_PRERAST_ARENA_SIZE - PANVK_GPU_PRERAST_VS_REGION_END == 32ull * 1024 * 1024);
   assert(PANVK_GPU_PRERAST_TESS_ARENA_SIZE - PANVK_GPU_PRERAST_TESS_DATA_OFFSET == 64ull * 1024 * 1024);

   /* Normal prerast keeps 65536 capacity up to 483 B/vertex */
   assert(record_capacity_for(PANVK_GPU_PRERAST_VS_REGION_END, 256) == 65536);

   /* Tessellation 8 MiB VS region never overflows RECORD_OFFSET..8 MiB */
   uint32_t strides[] = { 16, 64, 128, 256, 512, 1024 };
   for (unsigned i = 0; i < sizeof(strides) / sizeof(strides[0]); i++) {
      uint32_t cap = record_capacity_for(PANVK_GPU_PRERAST_TESS_VS_REGION_END, strides[i]);
      assert(cap > 0 && cap <= PANVK_GPU_PRERAST_MAX_INVOCATIONS);
      assert(PANVK_GPU_PRERAST_RECORD_OFFSET + (uint64_t)cap * strides[i] <=
             PANVK_GPU_PRERAST_TESS_VS_REGION_END);
      /* Even at max patch size 32 and 1 KiB/vertex, at least 199 patches fit */
      assert(cap / 32 >= 199);
   }
   return 0;
}
"""
        )

    def test_250_per_instance_attrib_vertex_frequency(self):
        text = PATCH_250.read_text()
        self.assertIn("uint32_t per_instance_attribs;", text)
        self.assertIn("vs.per_instance_attribs", text)
        self.assertEqual(
            text.count("+         cfg.frequency = MALI_ATTRIBUTE_FREQUENCY_VERTEX;"),
            4,
        )
        self.assertNotIn("+         cfg.frequency = MALI_ATTRIBUTE_FREQUENCY_INSTANCE;", text)
        self.assertIn("panvk_lower_vs_per_instance_attr", text)
        # Must cover both hw_vs and sw_vs (no stage == VERTEX && !internal filter)
        self.assertNotIn("nir->info.stage == MESA_SHADER_VERTEX && !nir->info.internal", text)


if __name__ == "__main__":
    unittest.main()
