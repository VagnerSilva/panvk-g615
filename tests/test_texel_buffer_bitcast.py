#!/usr/bin/env python3
"""Regression checks for 32-bit integer texel-buffer bit preservation."""

import json
import os
from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "patches/csf-v11/266-preserve-32bit-integer-texel-buffer-bits.patch"


class TexelBufferBitcastTests(unittest.TestCase):
    def test_patch_applies_strictly_after_patch_265(self):
        mesa = Path(os.environ.get(
            "PANVK_PRE_266_MESA",
            ROOT / "work/faux-hwc-perm-20261207/mesa",
        ))
        if not mesa.is_dir():
            self.skipTest(f"pre-266 Mesa tree not present: {mesa}")
        result = subprocess.run(
            ["git", "-C", str(mesa), "apply", "--check",
             "--whitespace=error", str(PATCH)],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_descriptor_markers_are_limited_to_32bit_integer_formats(self):
        text = PATCH.read_text()
        self.assertIn("desc->channel[channel].size != 32", text)
        self.assertIn(".pure_integer", text)
        self.assertIn("pan_format_is_32bit_integer", text)
        self.assertIn("pan_format_is_32bit_signed_integer", text)
        self.assertIn("UTIL_FORMAT_TYPE_SIGNED", text)
        self.assertIn("PAN_VA_BUF_CVT_SIGNED", text)

    def test_raw_bit_is_transportable_through_generated_descriptor(self):
        xml = (
            ROOT / "work/mesa/src/panfrost/genxml/v11.xml"
        ).read_text()
        self.assertIn(
            '<field name="Raw" size="1" start="22" type="bool"/>',
            xml,
        )
        nir_h = (
            ROOT / "work/mesa/src/panfrost/compiler/pan_nir.h"
        ).read_text()
        self.assertIn("handle, 7 * 4", nir_h)
        patch = PATCH.read_text()
        self.assertIn("PAN_VA_BUF_CVT_RAW      BITFIELD_BIT(22)", patch)
        self.assertNotIn("opaque[7] |= PAN_VA_BUF_CVT_RAW", patch)

    def test_float_load_has_signed_and_unsigned_raw_paths(self):
        text = PATCH.read_text()
        self.assertIn("pan_use_kraid(arch, b->shader->info.stage", text)
        self.assertIn("tex->dest_type == nir_type_float32", text)
        self.assertIn("nir_type_uint32", text)
        self.assertIn("nir_type_int32", text)
        self.assertIn("PAN_VA_BUF_CVT_SW_MASK", text)
        self.assertIn("nir_iand_imm(b, cvt", text)
        self.assertEqual(text.count("nir_bitcast_vector(b,"), 2)
        self.assertEqual(text.count("nir_load_global_cvt_pan("), 5)
        self.assertIn("nir_push_if", text)
        self.assertIn("nir_if_phi", text)
        self.assertIn("PAN_VA_BUF_CVT_RAW", text)
        self.assertIn("PAN_VA_BUF_CVT_SIGNED", text)

    def test_physical_report_has_all_twelve_bits_preserved(self):
        report = ROOT / (
            "build/mem-image-padding-20261207-2312/"
            "report-6ce02b3f8e15-20261208T053456Z.json"
        )
        if not report.is_file():
            self.skipTest(f"physical report not present: {report}")
        data = json.loads(report.read_text())
        case = next(
            item for item in data["core"]
            if item["id"] == "compat.texel_buffer_type_punning"
        )
        self.assertEqual(case["verdict"], "pass")
        self.assertEqual(len(case["evidence"]), 12)
        self.assertTrue(all(item["ok"] for item in case["evidence"]))


if __name__ == "__main__":
    unittest.main()
