import os
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MESA = Path(
    os.environ.get("PANVK_MESA_SOURCE", ROOT / "work/mesa")
)


class Patch268ViewportContractTests(unittest.TestCase):
    def test_constant_vp0_preserves_viewport_passthrough_and_vp_runs(self):
        shader = (
            MESA / "src/panfrost/vulkan/panvk_vX_shader.c"
        ).read_text()
        draw = (
            MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c"
        ).read_text()
        draw_header = (
            MESA / "src/panfrost/vulkan/panvk_cmd_draw.h"
        ).read_text()

        self.assertIn(
            "if ((gs->outputs_written & VARYING_BIT_VIEWPORT) &&\n"
            "          (gs->outputs_written & VARYING_BIT_POS))",
            shader,
        )
        self.assertIn(
            "return gs->gpu_prerast.gs.scissor_clip_loc ? gs : NULL;",
            draw_header,
        )
        self.assertIn(
            "panlib_vp_runs_launch_struct(ctx, grid, barrier, *args)",
            draw,
        )
        self.assertIn("gpu_prerast_launch_vp_runs(", draw)
        self.assertIn("gpu_prerast_wait_compute(cmdbuf);", draw)
        self.assertIn(
            "gpu_prerast_vp_runs(cmdbuf, &generated, use->header, cptr.gpu);",
            draw,
        )

    def test_const0_dispatch_is_bounded_and_has_generic_fallback(self):
        draw = (
            MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c"
        ).read_text()
        shader = (
            MESA / "src/panfrost/vulkan/panvk_vX_shader.c"
        ).read_text()

        self.assertIn("gpu_prerast_use_const0_vp_runs", draw)
        self.assertIn(
            "gpu_prerast_direct_const0_triangles(",
            draw,
        )
        self.assertIn(
            "panlib_1d(1)",
            draw,
        )
        self.assertIn(
            "panlib_vp_runs_launch_struct",
            draw,
        )
        self.assertIn("gsi->constant_viewport_index", draw)
        self.assertIn("gsi->viewport_index != 0", draw)
        self.assertIn("args->prim == MESA_PRIM_TRIANGLE_STRIP", draw)
        self.assertIn(
            "generated.index.buffer_dev_addr = use->in_indices;",
            draw,
        )
        self.assertIn(
            "generated.indirect.buffer_dev_addr = use->counts;",
            draw,
        )
        self.assertIn("generated.prim = use->prim;", draw)
        self.assertIn(
            "if ((gs->outputs_written & VARYING_BIT_VIEWPORT) &&\n"
            "          (gs->outputs_written & VARYING_BIT_POS))",
            shader,
        )


if __name__ == "__main__":
    unittest.main()
