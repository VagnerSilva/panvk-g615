#!/usr/bin/env python3
"""Regression checks for 32-bit integer texel-buffer bit preservation."""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "patches/csf-v11/266-preserve-32bit-integer-texel-buffer-bits.patch"
MESA = Path(os.environ.get("PANVK_MESA_SOURCE", ROOT / "work/mesa"))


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


class BufferConversionMetadataTests(unittest.TestCase):
    def setUp(self):
        compiler = MESA / "src/panfrost/compiler/pan_compiler.h"
        if not compiler.is_file() or "PAN_VA_BUF_CVT_SW_MASK" not in compiler.read_text():
            self.skipTest("set PANVK_MESA_SOURCE to a disposable tree with patch 266")

    def test_common_emission_removes_private_bits_without_mutating_metadata(self):
        header = (MESA / "src/panfrost/compiler/pan_nir.h").read_text()
        names = (
            "pan_nir_sanitize_buffer_conversion",
            "pan_nir_load_buffer_cvt",
            "pan_nir_store_buffer_cvt",
        )
        helpers = []
        for name in names:
            match = re.search(
                r"static inline [^\n]+\n" + name + r"\(", header,
            )
            if not match:
                break
            end = header.index("\n}\n", match.start()) + len("\n}\n")
            helpers.append(header[match.start():end])
        if len(helpers) != len(names):
            helpers = [r"""
static inline nir_def *
pan_nir_load_buffer_cvt(nir_builder *b, unsigned components, unsigned bits,
                        nir_def *addr, nir_def *cvt, nir_alu_type type,
                        unsigned arch)
{
   return nir_load_global_cvt_pan(b, components, bits, addr, cvt, type);
}
static inline void
pan_nir_store_buffer_cvt(nir_builder *b, nir_def *value, nir_def *addr,
                         nir_def *cvt, nir_alu_type type, unsigned arch)
{
   nir_store_global_cvt_pan(b, value, addr, cvt, type);
}
"""]
        compiler = (MESA / "src/panfrost/compiler/pan_compiler.h").read_text()
        start = compiler.index("#define PAN_VA_BUF_CVT_NO_ALPHA")
        defines = compiler[start:compiler.index("\n\n", start)]
        source = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#define BITFIELD_BIT(n) (UINT32_C(1) << (n))
typedef struct { uint32_t word; } nir_def;
typedef unsigned nir_alu_type;
typedef struct { nir_def masked; uint32_t emitted; unsigned masks; } nir_builder;
static nir_def *nir_iand_imm(nir_builder *b, nir_def *cvt, uint32_t mask)
{
   b->masked.word = cvt->word & mask;
   b->masks++;
   return &b->masked;
}
static nir_def *nir_load_global_cvt_pan(nir_builder *b, unsigned components,
                                       unsigned bits, nir_def *addr,
                                       nir_def *cvt, nir_alu_type type)
{
   b->emitted = cvt->word;
   return cvt;
}
struct store_indices { int unused; nir_alu_type src_type; };
static void test_store_global_cvt_pan(nir_builder *b, nir_def *value,
                                      nir_def *addr, nir_def *cvt,
                                      struct store_indices indices)
{
   b->emitted = cvt->word;
}
#define nir_store_global_cvt_pan(b, value, addr, cvt, ...) \
   test_store_global_cvt_pan(b, value, addr, cvt, \
                            (struct store_indices){0, __VA_ARGS__})
""" + defines + "\n" + "\n".join(helpers) + r"""
int main(void)
{
   const uint32_t words[] = {
      PAN_VA_BUF_CVT_RAW | PAN_VA_BUF_CVT_SIGNED | 0x12345,
      0, 0x12345, PAN_VA_BUF_CVT_RAW | 0x12345,
      PAN_VA_BUF_CVT_RAW | PAN_VA_BUF_CVT_SW_MASK | 0x12345,
      0x3fffffff,
   };
   for (unsigned i = 0; i < sizeof(words) / sizeof(words[0]); i++) {
      nir_builder b = {0};
      nir_def cvt = {words[i]}, addr = {0}, value = {0};
      pan_nir_load_buffer_cvt(&b, 4, 32, &addr, &cvt, 32, 11);
      if (b.emitted != (words[i] & ~PAN_VA_BUF_CVT_SW_MASK)) {
         fprintf(stderr, "load leaked metadata: 0x%08x\n", b.emitted);
         return 1;
      }
      assert(cvt.word == words[i]);
      assert(b.masks == 1);
      b.masks = 0;
      pan_nir_store_buffer_cvt(&b, &value, &addr, &cvt, 32, 11);
      assert(b.emitted == (words[i] & ~PAN_VA_BUF_CVT_SW_MASK));
      assert(cvt.word == words[i]);
      assert(b.masks == 1);
      b.masks = 0;
      pan_nir_load_buffer_cvt(&b, 4, 32, &addr, &cvt, 32, 8);
      assert(b.emitted == words[i] && b.masks == 0);
      pan_nir_store_buffer_cvt(&b, &value, &addr, &cvt, 32, 8);
      assert(b.emitted == words[i] && b.masks == 0);
   }
   return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="panvk-buffer-cvt-") as temp:
            code = Path(temp) / "check.c"
            binary = Path(temp) / "check"
            code.write_text(source)
            result = subprocess.run(
                [os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Werror",
                 "-Wno-unused-function", str(code), "-o", str(binary)],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            result = subprocess.run(
                [str(binary)], capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_texel_and_storage_consumers_use_common_emission(self):
        tex = (MESA / "src/panfrost/compiler/pan_nir_lower_tex.c").read_text()
        tex = tex[tex.index("va_lower_txf_buf("):tex.index("va_pack_tex_handle(")]
        self.assertEqual(tex.count("pan_nir_load_buffer_cvt("), 4)
        self.assertNotIn("nir_load_global_cvt_pan(", tex)
        self.assertNotIn("nir_iand_imm(", tex)
        self.assertIn("nir_test_mask(b, cvt, PAN_VA_BUF_CVT_SIGNED)", tex)
        self.assertIn("nir_test_mask(b, cvt, PAN_VA_BUF_CVT_RAW)", tex)
        storage = (
            MESA / "src/panfrost/compiler/bifrost/bifrost_nir.c"
        ).read_text()
        start = storage.index("\nlower_buf_image_access(")
        storage = storage[start:storage.index(
            "\npan_nir_lower_buf_image_access(", start,
        )]
        self.assertIn("pan_nir_load_buffer_cvt(", storage)
        self.assertIn("pan_nir_store_buffer_cvt(", storage)
        self.assertNotIn("nir_load_global_cvt_pan(", storage)
        self.assertNotIn("nir_store_global_cvt_pan(", storage)

    def test_real_nir_emission_and_optimization(self):
        binary = os.environ.get("PANVK_BUFFER_CVT_TEST")
        if not binary:
            self.skipTest("PANVK_BUFFER_CVT_TEST must identify the built NIR executable")
        result = subprocess.run(
            [binary], capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.count("PASS "), 7, result.stdout)


if __name__ == "__main__":
    unittest.main()
