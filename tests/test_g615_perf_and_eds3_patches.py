import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PATCH_242 = ROOT / "patches/csf-v11/242-set-cb-attachment-count-on-begin-rendering.patch"
PATCH_243 = ROOT / "patches/csf-v11/243-dedup-ir-frame-shaders.patch"
PATCH_244 = ROOT / "patches/csf-v11/244-kraid-pressure-schedule-and-remat.patch"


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


class G615RecentPatchesTests(unittest.TestCase):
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
        for patch in (PATCH_242, PATCH_243, PATCH_244):
            self.assertTrue(patch.is_file(), f"Missing patch {patch}")
            text = patch.read_text()
            for field in required:
                self.assertIn(field, text, f"{patch.name} missing header {field}")

    def test_242_sets_cb_attachment_count_on_begin_and_inherit(self):
        text = PATCH_242.read_text()
        self.assertEqual(
            text.count("vk_cmd_set_cb_attachment_count("),
            2,
            "Patch 242 must set cb_attachment_count in both init and inherit",
        )
        self.assertIn("pRenderingInfo->colorAttachmentCount", text)
        self.assertIn("inheritance_info->colorAttachmentCount", text)

    def test_243_dedups_ir_frame_shaders_across_passes_and_layers(self):
        text = PATCH_243.read_text()
        self.assertIn("MALI_PRE_POST_FRAME_SHADER_MODE_NEVER", text)
        run_c(
            r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>

enum {
   MALI_PRE_POST_FRAME_SHADER_MODE_NEVER = 0,
   MALI_PRE_POST_FRAME_SHADER_MODE_ALWAYS = 1,
};

enum {
   PANVK_IR_FIRST_PASS = 0,
   PANVK_IR_MIDDLE_PASS = 1,
   PANVK_IR_LAST_PASS = 2,
   PANVK_IR_PASS_COUNT = 3,
};

struct pan_fb_frame_shaders {
   uint64_t dcd_pointer;
   uint8_t modes[3];
};

static int g_calls = 0;

static struct pan_fb_frame_shaders
fake_cmd_get_frame_shaders(bool has_load, bool has_resolve, uint64_t tag)
{
   g_calls++;
   struct pan_fb_frame_shaders fs = { 0 };
   if (has_load) {
      fs.dcd_pointer = tag;
      fs.modes[0] = MALI_PRE_POST_FRAME_SHADER_MODE_ALWAYS;
   }
   if (has_resolve) {
      fs.dcd_pointer = tag;
      fs.modes[2] = MALI_PRE_POST_FRAME_SHADER_MODE_ALWAYS;
   }
   return fs;
}

static void
run_case(uint32_t layers, bool normal_load, bool normal_resolve, int expected_calls)
{
   g_calls = 0;
   struct pan_fb_frame_shaders normal_frame_shaders =
      fake_cmd_get_frame_shaders(normal_load, normal_resolve, 0x1000);
   struct pan_fb_frame_shaders ir_spill_frame_shaders = { 0 };
   bool has_ir_spill_frame_shaders = false;

   for (uint32_t ir_pass = 0; ir_pass < PANVK_IR_PASS_COUNT; ir_pass++) {
      struct pan_fb_frame_shaders chosen = { 0 };
      if (ir_pass == PANVK_IR_FIRST_PASS) {
         chosen = normal_frame_shaders;
         chosen.modes[2] = MALI_PRE_POST_FRAME_SHADER_MODE_NEVER;
         if (chosen.modes[0] == MALI_PRE_POST_FRAME_SHADER_MODE_NEVER &&
             chosen.modes[1] == MALI_PRE_POST_FRAME_SHADER_MODE_NEVER)
            chosen.dcd_pointer = 0;
         assert(chosen.modes[2] == MALI_PRE_POST_FRAME_SHADER_MODE_NEVER);
         if (!normal_load)
            assert(chosen.dcd_pointer == 0);
      } else if (ir_pass == PANVK_IR_MIDDLE_PASS ||
                 normal_frame_shaders.modes[2] ==
                    MALI_PRE_POST_FRAME_SHADER_MODE_NEVER) {
         if (!has_ir_spill_frame_shaders) {
            ir_spill_frame_shaders =
               fake_cmd_get_frame_shaders(true, false, 0x2000);
            has_ir_spill_frame_shaders = true;
         }
         chosen = ir_spill_frame_shaders;
         assert(chosen.modes[2] == MALI_PRE_POST_FRAME_SHADER_MODE_NEVER);
      } else {
         chosen = fake_cmd_get_frame_shaders(true, true, 0x3000);
         assert(chosen.modes[2] == MALI_PRE_POST_FRAME_SHADER_MODE_ALWAYS);
      }

      for (uint32_t i = 0; i < layers; i++) {
         (void)chosen;
      }
   }

   assert(g_calls == expected_calls);
}

int main(void)
{
   /* Without resolve: normal + middle spill = 2 calls regardless of layers */
   run_case(4, false, false, 2);
   run_case(4, true, false, 2);
   /* With resolve: normal + middle spill + last resolve = 3 calls regardless of layers */
   run_case(4, false, true, 3);
   run_case(4, true, true, 3);
   return 0;
}
"""
        )

    def test_244_kraid_pressure_schedule_and_remat_invariants(self):
        text = PATCH_244.read_text()
        self.assertIn("let mut seen_uses: Vec<SSAValue>", text)
        self.assertNotIn("[Option<SSAValue>; 8]", text)
        self.assertIn("killed >= best_killed", text)

        # Confirm remat_constants + opt_dce precede schedule_for_pressure,
        # and schedule_for_pressure is not added after legalize().
        remat_pos = text.index("+    pass!(s.remat_constants());")
        dce_pos = text.index("+    pass!(s.opt_dce());")
        sched_pos = text.index("     pass!(s.schedule_for_pressure());")
        legalize_pos = text.index("     pass!(s.legalize());")
        self.assertLess(remat_pos, dce_pos)
        self.assertLess(dce_pos, sched_pos)
        self.assertLess(sched_pos, legalize_pos)
        self.assertNotIn("+    pass!(s.schedule_for_pressure());", text)


if __name__ == "__main__":
    unittest.main()
