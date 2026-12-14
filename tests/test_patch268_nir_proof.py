import os
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MESA = Path(os.environ.get("PANVK_MESA_SOURCE", ROOT / "work/mesa"))


class Patch268NirProofTests(unittest.TestCase):
    def test_viewport_proof_rejects_unrecognized_io_write_forms(self):
        shader = (
            MESA / "src/panfrost/vulkan/panvk_vX_shader.c"
        ).read_text()
        helper = shader[
            shader.index("panvk_gs_constant_viewport_index("):
            shader.index("struct panvk_lower_sysvals_context")
        ]

        self.assertIn("nir_intrinsic_has_io_semantics(intr)", helper)
        self.assertIn(
            "if (intr->intrinsic != nir_intrinsic_store_output)\n"
            "         return false;",
            helper,
        )
        self.assertIn(
            "nir_io_semantics sem = nir_intrinsic_io_semantics(intr);",
            helper,
        )
        self.assertIn("if (intr->intrinsic == nir_intrinsic_emit_vertex)",
                      helper)


if __name__ == "__main__":
    unittest.main()
