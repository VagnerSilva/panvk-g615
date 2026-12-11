/*
 * SPDX-License-Identifier: MIT
 *
 * Standalone NIR emission checks; this does not execute GPU memory accesses.
 */
#ifndef PAN_ARCH
#define PAN_ARCH 11
#endif
#if PAN_ARCH != 11
#error "This diagnostic targets the G615 v11 conversion contract"
#endif
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "panfrost/compiler/pan_nir.h"
#include "panfrost/genxml/v11_pack.h"
#include "panfrost/lib/pan_format.h"
#include "util/ralloc.h"

#ifdef NDEBUG
#undef NDEBUG
#endif
#include <assert.h>

struct conversion_case {
   const char *name;
   enum pipe_format format;
   nir_alu_type type;
   bool raw;
   bool signed_integer;
   bool compatibility;
};

static void
check_mask(nir_def *value, nir_def *original)
{
   assert(nir_def_instr(value)->type == nir_instr_type_alu);
   nir_alu_instr *mask = nir_instr_as_alu(nir_def_instr(value));
   assert(mask->op == nir_op_iand);
   if (original)
      assert(mask->src[0].src.ssa == original);
   assert(nir_src_is_const(mask->src[1].src));
   assert(nir_src_as_uint(mask->src[1].src) == ~PAN_VA_BUF_CVT_SW_MASK);
}

static void
check_case(const struct conversion_case *test, bool dump)
{
   const nir_shader_compiler_options options = {0};
   nir_builder b =
      nir_builder_init_simple_shader(MESA_SHADER_COMPUTE, &options,
                                     "%s", test->name);
   struct MALI_INTERNAL_CONVERSION conversion = {
      .memory_format = GENX(pan_format_from_pipe_format)(test->format)->hw,
      .raw = pan_format_is_32bit_integer(test->format),
   };
   struct mali_internal_conversion_packed packed;
   MALI_INTERNAL_CONVERSION_pack(&packed, &conversion);
   uint32_t original = packed.opaque[0];
   if (pan_format_is_32bit_signed_integer(test->format))
      original |= PAN_VA_BUF_CVT_SIGNED;
   nir_def *cvt = nir_imm_int(&b, original);
   nir_def *raw = nir_test_mask(&b, cvt, PAN_VA_BUF_CVT_RAW);
   nir_def *signed_integer = nir_test_mask(&b, cvt, PAN_VA_BUF_CVT_SIGNED);
   nir_intrinsic_instr *metadata = nir_store_global(
      &b, nir_vec2(&b, nir_b2i32(&b, raw), nir_b2i32(&b, signed_integer)),
      nir_imm_int64(&b, 16));
   nir_def *addr = nir_imm_int64(&b, 8);
   nir_def *value;
   if (test->compatibility) {
      nir_tex_instr *tex = nir_tex_instr_create(b.shader, 3);
      tex->op = nir_texop_txf;
      tex->sampler_dim = GLSL_SAMPLER_DIM_BUF;
      tex->coord_components = 1;
      tex->dest_type = nir_type_float32;
      tex->src[0].src_type = nir_tex_src_texture_handle;
      tex->src[0].src = nir_src_for_ssa(nir_imm_int(&b, 0));
      tex->src[1].src_type = nir_tex_src_sampler_handle;
      tex->src[1].src = nir_src_for_ssa(nir_imm_int(&b, 0));
      tex->src[2].src_type = nir_tex_src_coord;
      tex->src[2].src = nir_src_for_ssa(nir_imm_int(&b, 0));
      nir_def_init(&tex->instr, &tex->def, 4, 32);
      nir_builder_instr_insert(&b, &tex->instr);
      value = &tex->def;
   } else {
      value = pan_nir_load_buffer_cvt(&b, 4, 32, addr, cvt, test->type, 11);
   }
   nir_alu_type stored_type =
      test->compatibility ? nir_type_float32 : test->type;
   pan_nir_store_buffer_cvt(&b, value, addr, cvt, stored_type, 11);
   if (dump) {
      fprintf(stdout, "\n%s: before texture lowering\n", test->name);
      nir_print_shader(b.shader, stdout);
   }
   if (test->compatibility) {
      bool lowered = pan_nir_lower_tex(b.shader, 11);
      assert(lowered);
      unsigned descriptors = 0;
      nir_foreach_block(block, b.impl) {
         nir_foreach_instr(instr, block) {
            if (instr->type != nir_instr_type_intrinsic)
               continue;
            nir_intrinsic_instr *intr = nir_instr_as_intrinsic(instr);
            if (intr->intrinsic == nir_intrinsic_load_ssbo) {
               nir_def_rewrite_uses(&intr->def, cvt);
               descriptors++;
            }
         }
      }
      assert(descriptors == 1);
   }
   nir_intrinsic_instr *loads[3];
   unsigned load_count = 0;
   nir_intrinsic_instr *store = NULL;
   nir_foreach_block(block, b.impl) {
      nir_foreach_instr(instr, block) {
         if (instr->type != nir_instr_type_intrinsic)
            continue;
         nir_intrinsic_instr *intr = nir_instr_as_intrinsic(instr);
         if (intr->intrinsic == nir_intrinsic_load_global_cvt_pan) {
            assert(load_count < ARRAY_SIZE(loads));
            loads[load_count++] = intr;
         }
         if (intr->intrinsic == nir_intrinsic_store_global_cvt_pan) {
            assert(!store);
            store = intr;
         }
      }
   }
   assert(store);
   assert(load_count == (test->compatibility ? 3 : 1));
   for (unsigned i = 0; i < load_count; i++)
      check_mask(loads[i]->src[1].ssa, test->compatibility ? NULL : cvt);
   check_mask(store->src[2].ssa, cvt);
   if (test->compatibility) {
      assert(nir_intrinsic_dest_type(loads[0]) == nir_type_int32);
      assert(nir_intrinsic_dest_type(loads[1]) == nir_type_uint32);
      assert(nir_intrinsic_dest_type(loads[2]) == nir_type_float32);
   } else {
      assert(nir_intrinsic_dest_type(loads[0]) == test->type);
   }
   assert(nir_intrinsic_src_type(store) == stored_type);
   nir_validate_shader(b.shader, "buffer conversion emission");
   if (dump) {
      fprintf(stdout, "\n%s: emitted LD_CVT/ST_CVT\n", test->name);
      nir_print_shader(b.shader, stdout);
   }
   while (nir_opt_constant_folding(b.shader))
      ;
   nir_opt_copy_prop(b.shader);
   nir_opt_cse(b.shader);
   nir_validate_shader(b.shader, "optimized buffer conversion");
   uint32_t expected = original & ~PAN_VA_BUF_CVT_SW_MASK;
   for (unsigned i = 0; i < load_count; i++) {
      assert(nir_src_is_const(loads[i]->src[1]));
      assert(nir_src_as_uint(loads[i]->src[1]) == expected);
   }
   assert(nir_src_is_const(store->src[2]));
   assert(nir_src_as_uint(store->src[2]) == expected);
   assert((expected & PAN_VA_BUF_CVT_SW_MASK) == 0);
   assert((expected & PAN_VA_BUF_CVT_RAW) == (original & PAN_VA_BUF_CVT_RAW));
   const nir_const_value *flags = nir_src_as_const_value(metadata->src[0]);
   assert(flags);
   assert(flags[0].u32 == test->raw);
   assert(flags[1].u32 == test->signed_integer);
   if (dump) {
      fprintf(stdout, "\n%s: optimized NIR\n", test->name);
      nir_print_shader(b.shader, stdout);
   }
   fprintf(stdout, "PASS %s: cvt=0x%08x cvt_hw=0x%08x\n",
           test->name, original, expected);
   ralloc_free(b.shader);
}

int
main(int argc, char **argv)
{
   bool dump = argc == 2 && strcmp(argv[1], "--dump") == 0;
   if (argc > 1 && !dump) {
      fprintf(stderr, "usage: %s [--dump]\n", argv[0]);
      return 2;
   }
   const struct conversion_case cases[] = {
      {"SINT integer/storage", PIPE_FORMAT_R32_SINT, nir_type_int32, true, true, false},
      {"UINT integer/storage", PIPE_FORMAT_R32_UINT, nir_type_uint32, true, false, false},
      {"SINT compatibility load", PIPE_FORMAT_R32_SINT, nir_type_int32, true, true, true},
      {"UINT compatibility load", PIPE_FORMAT_R32_UINT, nir_type_uint32, true, false, true},
      {"FLOAT", PIPE_FORMAT_R32_FLOAT, nir_type_float32, false, false, false},
      {"UNORM", PIPE_FORMAT_R8_UNORM, nir_type_float32, false, false, false},
      {"SNORM", PIPE_FORMAT_R8_SNORM, nir_type_float32, false, false, false},
   };
   for (unsigned i = 0; i < sizeof(cases) / sizeof(cases[0]); i++)
      check_case(&cases[i], dump);
   return 0;
}
