import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MESA = Path(os.environ.get("PANVK_MESA_SOURCE", ROOT / "work/mesa"))


def run_c(source, cc_args=()):
    with tempfile.TemporaryDirectory(prefix="panvk-g615-shared-") as temp:
        code = Path(temp) / "test.c"
        binary = Path(temp) / "test"
        code.write_text(source)
        result = subprocess.run(
            [os.environ.get("CC", "cc"), "-std=gnu11", "-Wall", "-Werror",
             str(code), "-o", str(binary), *cc_args], capture_output=True, text=True)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)
        subprocess.run([str(binary)], check=True, timeout=30)


class G615SharedFixTests(unittest.TestCase):
    def test_host_event_wait_resolves_gpu_dependencies(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_event.c").read_text()
        wait = source[source.index("cmd_wait_event("):]
        mask = re.search(
            r"   uint32_t dst_mask = vk_stages_to_subqueue_mask\(.*?"
            r"(?=   bool has_wait_ops)", wait, re.DOTALL)
        self.assertIsNotNone(mask)
        run_c(r"""
#include <assert.h>
#include <stdint.h>
#define PANVK_SUBQUEUE_COUNT 3
#define VK_PIPELINE_STAGE_2_HOST_BIT 256
#define BITFIELD_MASK(n) ((1u << (n)) - 1)
#define SYNC_SCOPE_SECOND 1
#define u_foreach_bit(i, mask) \
   for (uint32_t i = 0; i < 3; i++) if ((mask) & (1u << i))
typedef uint64_t VkPipelineStageFlags2;
typedef struct { VkPipelineStageFlags2 src, dst; } VkDependencyInfo;
struct panvk_device { int unused; };
struct panvk_cs_deps { struct { uint32_t wait_subqueue_mask; } dst[3]; };
static inline VkPipelineStageFlags2
vk_collect_dependency_info_src_stages(const VkDependencyInfo *info)
{ return info->src; }
static inline VkPipelineStageFlags2
vk_collect_dependency_info_dst_stages(const VkDependencyInfo *info)
{ return info->dst; }
static uint32_t
vk_stages_to_subqueue_mask(struct panvk_device *dev,
                          VkPipelineStageFlags2 stages, int scope)
{ return stages & 7; }
static struct panvk_cs_deps
resolve(VkPipelineStageFlags2 src, VkPipelineStageFlags2 dst,
        struct panvk_cs_deps deps)
{
   struct panvk_device device = {0}, *dev = &device;
   VkDependencyInfo dependency = {src, dst};
   const VkDependencyInfo *info = &dependency;
""" + mask.group() + r"""
   (void)dst_mask;
   return deps;
}
static void check(struct panvk_cs_deps deps, uint32_t a, uint32_t b, uint32_t c)
{
   assert(deps.dst[0].wait_subqueue_mask == a);
   assert(deps.dst[1].wait_subqueue_mask == b);
   assert(deps.dst[2].wait_subqueue_mask == c);
}
int main(void)
{
   struct panvk_cs_deps empty = {0};
   check(resolve(VK_PIPELINE_STAGE_2_HOST_BIT,
                 VK_PIPELINE_STAGE_2_HOST_BIT, empty), 7, 7, 7);
   check(resolve(VK_PIPELINE_STAGE_2_HOST_BIT, 4, empty), 0, 0, 7);
   check(resolve(VK_PIPELINE_STAGE_2_HOST_BIT, 7, empty), 7, 7, 7);
   check(resolve(VK_PIPELINE_STAGE_2_HOST_BIT | 4, 1, empty), 7, 0, 0);
   check(resolve(VK_PIPELINE_STAGE_2_HOST_BIT, 0, empty), 0, 0, 0);
   empty.dst[0].wait_subqueue_mask = 4;
   check(resolve(4, 1, empty), 4, 0, 0);
   return 0;
}
""")

    def test_multi_draw_keeps_draw_id_for_skipped_and_indexed_entries(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        functions = []
        for name in ("CmdDrawMultiEXT", "CmdDrawMultiIndexedEXT"):
            match = re.search(
                rf"VKAPI_ATTR void VKAPI_CALL\npanvk_per_arch\({name}\)"
                r"\([^)]*\)\n\{.*?\n\}",
                source, re.DOTALL,
            )
            self.assertIsNotNone(match, name)
            functions.append(match.group())
        run_c(r"""
#include <assert.h>
#include <stdint.h>
#include <stddef.h>
#include <limits.h>
#define VKAPI_ATTR
#define VKAPI_CALL
#define panvk_per_arch(name) name
#define VK_FROM_HANDLE(type, name, handle) struct type *name = (handle)
struct panvk_cmd_buffer { int unused; };
typedef struct panvk_cmd_buffer *VkCommandBuffer;
typedef struct { uint32_t firstVertex, vertexCount; } VkMultiDrawInfoEXT;
typedef struct { uint32_t firstIndex, indexCount; int32_t vertexOffset; }
   VkMultiDrawIndexedInfoEXT;
struct panvk_draw_info {
   struct { uint32_t offset; } index;
   struct { int32_t base; uint32_t count; } vertex;
   struct { uint32_t base, count; } instance;
   struct { uint32_t draw_index; } indirect;
   int prim;
};
static struct panvk_draw_info recorded[8];
static unsigned count;
static int panvk_get_client_prim(struct panvk_cmd_buffer *cmd)
{ (void)cmd; return 7; }
static typeof(((struct panvk_draw_info *)0)->index)
panvk_draw_info_index(struct panvk_cmd_buffer *cmd, uint32_t first)
{ (void)cmd; return (typeof(((struct panvk_draw_info *)0)->index)){first}; }
static void panvk_cmd_draw(struct panvk_cmd_buffer *cmd, struct panvk_draw_info draw)
{ (void)cmd; recorded[count++] = draw; }
""" + "\n".join(functions) + r"""
int main(void)
{
   struct panvk_cmd_buffer cmd = {0};
   struct { VkMultiDrawInfoEXT info; int pad; } vertices[] = {
      {{3, 5}, 0}, {{7, 0}, 0}, {{9, 4}, 0},
   };
   CmdDrawMultiEXT(&cmd, 3, &vertices[0].info, 2, 6, sizeof(vertices[0]));
   assert(count == 2 && recorded[0].indirect.draw_index == 0 &&
          recorded[1].indirect.draw_index == 2);
   assert(recorded[1].vertex.base == 9 && recorded[1].instance.base == 6);
   VkMultiDrawIndexedInfoEXT indices[] = {{2, 1, -3}, {4, 2, 8}};
   int32_t offset = -5;
   CmdDrawMultiIndexedEXT(&cmd, 2, indices, 1, 0, sizeof(indices[0]), &offset);
   assert(count == 4 && recorded[2].index.offset == 2 &&
          recorded[3].indirect.draw_index == 1 && recorded[3].vertex.base == -5);
   CmdDrawMultiIndexedEXT(&cmd, 2, indices, 1, 0, sizeof(indices[0]), NULL);
   assert(count == 6 && recorded[4].vertex.base == -3 &&
          recorded[5].vertex.base == 8);
   CmdDrawMultiEXT(&cmd, 3, &vertices[0].info, 0, 0, sizeof(vertices[0]));
   assert(count == 6);
   return 0;
}
""")

    def test_native_geometry_limits_do_not_override_g615(self):
        source = (MESA / "src/panfrost/vulkan/panvk_vX_physical_device.c").read_text()
        match = re.search(
            r"if\s*\(([^)]*instance->drirc\.misc\.enable_gs_xfb[^)]*)\)\s*"
            r"\{\s*properties->maxGeometryShaderInvocations\s*=\s*32;",
            source,
        )
        self.assertIsNotNone(match)
        limit = re.search(r"\.maxGeometryShaderInvocations\s*=\s*([^,]+),", source)
        self.assertIsNotNone(limit)
        for arch in (9, 10, 11, 12):
            with self.subTest(arch=arch):
                run_c(r"""
#include <assert.h>
#include <stdbool.h>
#define PAN_ARCH """ + str(arch) + r"""
struct instance { struct { struct { bool enable_gs_xfb; } misc; } drirc; };
static int geometry_limit(void) { return """ + limit.group(1) + r"""; }
static bool uses_native_limits(struct instance *instance)
{
   return """ + match.group(1) + r""";
}
int main(void)
{
   struct instance instance = {0};
   assert(geometry_limit() == (PAN_ARCH == 11 ? 64 : PAN_ARCH >= 10 ? 32 : 0));
   assert(!uses_native_limits(&instance));
   instance.drirc.misc.enable_gs_xfb = true;
   assert(uses_native_limits(&instance) == (PAN_ARCH != 11));
   return 0;
}
""")

    def test_transform_feedback_features_preserve_geometry_debug_gate(self):
        source = (MESA / "src/panfrost/vulkan/panvk_vX_physical_device.c").read_text()
        expressions = []
        for field in ("EXT_transform_feedback", "transformFeedback", "geometryStreams"):
            match = re.search(rf"\.{field}\s*=\s*([^,]+),", source)
            self.assertIsNotNone(match, field)
            expressions.append(match.group(1))
        for arch in (9, 10, 11):
            with self.subTest(arch=arch):
                run_c(r"""
#include <assert.h>
#include <stdbool.h>
#define PAN_ARCH """ + str(arch) + r"""
static bool no_gs;
#define PANVK_DEBUG(flag) no_gs
static bool extension(void) { return """ + expressions[0] + r"""; }
static bool xfb(void) { return """ + expressions[1] + r"""; }
static bool streams(void) { return """ + expressions[2] + r"""; }
int main(void)
{
   assert(extension() == (PAN_ARCH >= 10));
   assert(xfb() == (PAN_ARCH >= 10));
   assert(streams() == (PAN_ARCH >= 10));
   no_gs = true;
   assert(extension() == (PAN_ARCH >= 10));
   assert(xfb() == (PAN_ARCH >= 10));
   assert(!streams());
   return 0;
}
""")

    def test_tessellation_feature_preserves_geometry_debug_gate(self):
        source = (MESA / "src/panfrost/vulkan/panvk_vX_physical_device.c").read_text()
        geometry = re.search(r"\.geometryShader\s*=\s*([^,]+),", source)
        tessellation = re.search(r"\.tessellationShader\s*=\s*([^,]+),", source)
        self.assertIsNotNone(geometry)
        self.assertIsNotNone(tessellation)
        for arch in (9, 10, 11):
            with self.subTest(arch=arch):
                run_c(r"""
#include <assert.h>
#include <stdbool.h>
#define PAN_ARCH """ + str(arch) + r"""
static bool no_gs;
#define PANVK_DEBUG(flag) no_gs
/* F2 option A: v11 uses gpu_prerast GS; other archs keep the upstream drirc gate. */
static struct { struct { struct { bool enable_gs_xfb; } misc; } drirc; } inst;
static typeof(inst) *instance = &inst;
static bool geometry(void) { return """ + geometry.group(1) + r"""; }
static bool tessellation(void) { return """ + tessellation.group(1) + r"""; }
int main(void)
{
   assert(geometry() == (PAN_ARCH == 11));
   assert(tessellation() == (PAN_ARCH == 11));
   inst.drirc.misc.enable_gs_xfb = true;
   assert(geometry() == (PAN_ARCH >= 9));
   no_gs = true;
   assert(geometry() == (PAN_ARCH != 11));
   assert(tessellation() == (PAN_ARCH == 11));
   return 0;
}
""")

    def test_dynamic_fullscreen_run_selects_all_tiler_layers(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        start = source.index("if (layer_count == 0)")
        end = source.index("} else if (render_view_mask)", start)
        dynamic_fullscreen = source[start:end]
        self.assertRegex(
            dynamic_fullscreen,
            r"set_run_fullscreen_tiler_flags\(b, 0,\s*"
            r"BITFIELD_MASK\(MAX_LAYERS_PER_TILER_DESC\)\);",
        )

    def test_robust_ssbo_vectorizer_precedes_valhall_resource_lowering(self):
        source = (MESA / "src/panfrost/vulkan/panvk_vX_shader.c").read_text()
        match = re.search(
            r"panvk_lower_nir\(.*?\n\}", source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        lower = match.group()
        vectorize = lower.index("nir_opt_vectorize_robust_ssbo_loads")
        self.assertLess(lower.index("nir_lower_explicit_io, nir_var_mem_ssbo"), vectorize)
        self.assertLess(lower.index("nir_lower_robust_access"), vectorize)
        self.assertLess(vectorize, lower.index("valhall_lower_get_ssbo_size"))
        self.assertLess(vectorize, lower.index("valhall_pack_buf_idx"))
        self.assertRegex(
            lower,
            r"(?s)#if PAN_ARCH >= 9\s+"
            r"if \(PANVK_DEBUG\(ROBUST_SSBO_VEC\) && "
            r"stage == MESA_SHADER_FRAGMENT &&\s+"
            r"rs->storage_buffers != "
            r"VK_PIPELINE_ROBUSTNESS_BUFFER_BEHAVIOR_DISABLED_EXT\)"
            r".*?nir_opt_vectorize_robust_ssbo_loads",
        )
        robust_filter = re.search(
            r"static bool\nis_robust_ssbo_intr\(.*?\n\}", source, re.DOTALL,
        )
        self.assertIsNotNone(robust_filter)
        self.assertNotIn("nir_intrinsic_load_ssbo", robust_filter.group())
        self.assertIn("nir_intrinsic_store_ssbo", robust_filter.group())
        shader_hash = re.search(
            r"panvk_hash_state\(.*?\n\}", source, re.DOTALL,
        )
        self.assertIsNotNone(shader_hash)
        self.assertRegex(
            shader_hash.group(),
            r"const bool robust_ssbo_vec = PANVK_DEBUG\(ROBUST_SSBO_VEC\);"
            r"\s+_mesa_blake3_update\(&blake3_ctx, &robust_ssbo_vec, "
            r"sizeof\(robust_ssbo_vec\)\);",
        )

    def test_indirect_attribute_offsets_are_replayable(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        match = re.search(
            r"static void\npatch_vs_attribs\([^)]*\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
struct cs_index { unsigned reg; };
struct cs_builder { uint64_t regs[16]; };
struct vk_vertex_attribute_state { unsigned binding, offset; };
struct vk_vertex_input_state {
   struct vk_vertex_attribute_state attributes[3];
};
struct vk_dynamic_graphics_state {
   const struct vk_vertex_input_state *vi;
   unsigned vi_binding_strides[3];
};
struct panvk_shader_desc_state {
   struct { uint64_t dev_addr; unsigned size; } driver_set;
};
struct panvk_cmd_buffer {
   struct {
      struct {
         struct { unsigned attribs_changing_on_base_instance; } vi;
         struct {
            unsigned desc_repeat_count;
            struct panvk_shader_desc_state desc;
         } vs;
      } gfx;
   } state;
   struct { struct vk_dynamic_graphics_state dynamic_graphics_state; } vk;
   struct cs_builder builder;
};
struct panvk_draw_info {
   struct { unsigned index_size; } index;
   struct {
      uint64_t buffer_dev_addr, count_buffer_dev_addr;
      unsigned draw_count, stride;
   } indirect;
};
enum panvk_subqueue_id { PANVK_SUBQUEUE_COMPUTE };
enum { MALI_CS_CONDITION_GREATER, MALI_CS_CONDITION_NEQUAL,
       MALI_CS_CONDITION_LESS };
#define pan_size(type) 16
#define u_foreach_bit(i, mask) \
   for (unsigned i = 0; i < 3; i++) if ((mask) & (1u << i))
static struct cs_builder *panvk_get_cs_builder(
   struct panvk_cmd_buffer *cmd, enum panvk_subqueue_id q)
{ (void)q; return &cmd->builder; }
static struct cs_index cs_scratch_reg64(struct cs_builder *b, unsigned r)
{ (void)b; return (struct cs_index){r}; }
#define cs_scratch_reg32 cs_scratch_reg64
static void cs_move64_to(struct cs_builder *b, struct cs_index r, uint64_t v)
{ b->regs[r.reg] = v; }
static void panvk_cs_move_addr64(struct cs_builder *b, struct cs_index r,
                                uint64_t v)
{ cs_move64_to(b, r, v); }
static void cs_move32_to(struct cs_builder *b, struct cs_index r, uint32_t v)
{ b->regs[r.reg] = v; }
static void cs_load32_to(struct cs_builder *b, struct cs_index dst,
                         struct cs_index addr, unsigned off)
{ memcpy(&b->regs[dst.reg], (void *)(uintptr_t)(b->regs[addr.reg] + off), 4); }
static void cs_store32(struct cs_builder *b, struct cs_index src,
                       struct cs_index addr, unsigned off)
{ memcpy((void *)(uintptr_t)(b->regs[addr.reg] + off), &b->regs[src.reg], 4); }
static void cs_move_reg32(struct cs_builder *b, struct cs_index dst,
                          struct cs_index src)
{ cs_move32_to(b, dst, b->regs[src.reg]); }
static void cs_add_imm32(struct cs_builder *b, struct cs_index dst,
                         struct cs_index src, uint32_t v)
{ cs_move32_to(b, dst, (uint32_t)b->regs[src.reg] + v); }
static void cs_add_imm64(struct cs_builder *b, struct cs_index dst,
                         struct cs_index src, uint64_t v)
{ cs_move64_to(b, dst, b->regs[src.reg] + v); }
static void cs_umin32(struct cs_builder *b, struct cs_index dst,
                      struct cs_index a, struct cs_index c)
{ cs_move32_to(b, dst, b->regs[a.reg] < b->regs[c.reg] ?
                        b->regs[a.reg] : b->regs[c.reg]); }
static bool condition(struct cs_builder *b, int cond, struct cs_index r)
{
   int32_t value = b->regs[r.reg];
   return cond == MALI_CS_CONDITION_GREATER ? value > 0 :
          cond == MALI_CS_CONDITION_LESS ? value < 0 : value != 0;
}
#define cs_while(b, c, r) while (condition(b, c, r))
#define cs_if(b, c, r) if (condition(b, c, r))
#define cs_else(b) else
#define cs_flush_loads(b) ((void)(b))
#define cs_flush_stores(b) ((void)(b))
""" + match.group() + r"""
int main(void)
{
   uint32_t descriptors[3][3][4] = {0};
   uint32_t draws[3][5] = {{1, 1, 0, 3}, {1, 1, 0, 0}, {1, 1, 0, 7}};
   struct vk_vertex_input_state vi = {
      .attributes = {{.binding = 0, .offset = 12},
                     {.binding = 1, .offset = 27},
                     {.binding = 2, .offset = 4}},
   };
   struct panvk_cmd_buffer cmd = {
      .state.gfx.vi.attribs_changing_on_base_instance = 5,
      .state.gfx.vs = {
         .desc_repeat_count = 3,
         .desc.driver_set = {
            .dev_addr = (uintptr_t)descriptors,
            .size = sizeof(descriptors[0]),
         },
      },
      .vk.dynamic_graphics_state = {
         .vi = &vi, .vi_binding_strides = {20, 8, 0},
      },
   };
   struct panvk_draw_info draw = {
      .indirect = {
         .buffer_dev_addr = (uintptr_t)draws,
         .draw_count = 3, .stride = sizeof(draws[0]),
      },
   };
   for (unsigned i = 0; i < 3; i++) {
      descriptors[i][0][2] = 12;
      descriptors[i][1][2] = 27;
      descriptors[i][2][2] = 4;
   }
   for (unsigned replay = 0; replay < 3; replay++) {
      patch_vs_attribs(&cmd, &draw, PANVK_SUBQUEUE_COMPUTE);
      for (unsigned i = 0; i < 3; i++) {
         assert(descriptors[i][0][2] == 12 + draws[i][3] * 20);
         assert(descriptors[i][1][2] == 27);
         assert(descriptors[i][2][2] == 4);
      }
   }
   draw.index.index_size = 4;
   draws[0][4] = 0;
   draws[1][4] = 5;
   draws[2][4] = 1;
   patch_vs_attribs(&cmd, &draw, PANVK_SUBQUEUE_COMPUTE);
   for (unsigned i = 0; i < 3; i++)
      assert(descriptors[i][0][2] == 12 + draws[i][4] * 20);
   uint32_t count = 1;
   draw.indirect.count_buffer_dev_addr = (uintptr_t)&count;
   draws[0][4] = 9;
   draws[1][4] = 11;
   patch_vs_attribs(&cmd, &draw, PANVK_SUBQUEUE_COMPUTE);
   assert(descriptors[0][0][2] == 12 + 9 * 20);
   assert(descriptors[1][0][2] == 12 + 5 * 20);
   count = 0;
   draws[0][4] = 20;
   patch_vs_attribs(&cmd, &draw, PANVK_SUBQUEUE_COMPUTE);
   assert(descriptors[0][0][2] == 12 + 9 * 20);
   count = 4;
   cmd.vk.dynamic_graphics_state.vi_binding_strides[0] = 3;
   draws[0][4] = 0x80000001u;
   draws[1][4] = 0;
   draws[2][4] = 7;
   patch_vs_attribs(&cmd, &draw, PANVK_SUBQUEUE_COMPUTE);
   assert(descriptors[0][0][2] == 12u + 0x80000001u * 3u);
   assert(descriptors[1][0][2] == 12);
   assert(descriptors[2][0][2] == 12 + 7 * 3);
   const uint32_t firsts[] = {
      0, 1, 2, 7, 0x7fffffffu, 0x80000000u, 0x80000001u, 0xffffffffu,
   };
   const uint32_t strides[] = {1, 2, 3, 20, 0xffffffffu};
   count = 1;
   for (unsigned s = 0; s < sizeof(strides) / sizeof(strides[0]); s++) {
      cmd.vk.dynamic_graphics_state.vi_binding_strides[0] = strides[s];
      for (unsigned n = 0; n < sizeof(firsts) / sizeof(firsts[0]); n++) {
         draws[0][4] = firsts[n];
         patch_vs_attribs(&cmd, &draw, PANVK_SUBQUEUE_COMPUTE);
         assert(descriptors[0][0][2] == 12u + firsts[n] * strides[s]);
      }
   }
   return 0;
}
""")

    def test_placed_host_memory_uses_shareable_bo(self):
        source = (MESA / "src/panfrost/vulkan/panvk_device_memory.c").read_text()
        allocation = re.search(
            r"mem->bo = pan_kmod_bo_alloc\(device->kmod.dev,\s*(.*?),\s*"
            r"pAllocateInfo->allocationSize",
            source, re.DOTALL,
        )
        self.assertIsNotNone(allocation)
        shareable = re.search(r"bool shareable\s*=.*?;", source, re.DOTALL)
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
enum { VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT = 1 };
struct device {
   struct { struct { bool memoryMapPlaced; } enabled_features; } vk;
   struct { void *vm; } kmod;
};
struct memory_type { unsigned propertyFlags; };
static void *select_vm(struct device *device, struct memory_type *type,
                       bool can_be_exported)
{
   (void)type;
""" + (shareable.group() if shareable else "") + r"""
   return """ + allocation.group(1) + r""";
}
int main(void)
{
   int vm;
   struct device device = { .kmod.vm = &vm };
   struct memory_type type = { .propertyFlags = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT };
   assert(select_vm(&device, &type, false) == &vm);
   assert(select_vm(&device, &type, true) == NULL);
   device.vk.enabled_features.memoryMapPlaced = true;
   assert(select_vm(&device, &type, false) == NULL);
   type.propertyFlags = 0;
   assert(select_vm(&device, &type, false) == &vm);
   return 0;
}
""")

    def test_tess_viewport_requires_nested_prerasterization(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        match = re.search(
            r"if\s*(\(!nested\s*&&\s*\(gs\s*\|\|.*?\)\))\s*\{",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
enum { PANVK_GPU_PRERAST_POLY_NONE };
struct panvk_cmd_buffer { struct { struct { bool viewport; } gfx; } state; };
#define panvk_prerast_viewport_shader(gfx) ((gfx)->viewport)
static bool missing_required_path(struct panvk_cmd_buffer *cmdbuf, bool nested,
                                  bool gs, int poly_mode, bool xfb)
{
   (void)cmdbuf;
   return """ + match.group(1) + r""";
}
int main(void)
{
   struct panvk_cmd_buffer cmd = {0};
   assert(!missing_required_path(&cmd, false, false, 0, false));
   cmd.state.gfx.viewport = true;
   assert(missing_required_path(&cmd, false, false, 0, false));
   assert(!missing_required_path(&cmd, true, false, 0, false));
   return 0;
}
""")

    def test_raster_variant_follows_viewport_and_native_geometry(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        match = re.search(
            r"static const struct panvk_shader_variant \*\n"
            r"raster_vs_variant\([^)]*\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        for arch in (10, 11, 12):
            with self.subTest(arch=arch):
                run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#define PAN_ARCH """ + str(arch) + r"""
enum { PANVK_VS_VARIANT_GPU_PASSTHROUGH };
struct panvk_shader_variant { int marker; };
struct panvk_shader {
   struct { bool vp_scissor_loc; } gpu_prerast;
   struct panvk_shader_variant hw, passthrough;
};
struct panvk_cmd_buffer {
   struct { struct {
      struct { struct panvk_shader *shader; } vs, gs;
   } gfx; } state;
};
static const struct panvk_shader_variant *
get_hw_vs(const struct panvk_cmd_buffer *cmd)
{
   const struct panvk_shader *shader = cmd->state.gfx.gs.shader
                                          ? cmd->state.gfx.gs.shader
                                          : cmd->state.gfx.vs.shader;
   return &shader->hw;
}
static const struct panvk_shader_variant *
panvk_shader_gpu_prerast_variant(const struct panvk_shader *shader, int variant)
{
   (void)variant;
   return &shader->passthrough;
}
""" + match.group() + r"""
int main(void)
{
   struct panvk_shader vs = { .hw.marker = 0, .passthrough.marker = 1 };
   struct panvk_shader gs = { .hw.marker = 2 };
   struct panvk_cmd_buffer cmd = { .state.gfx.vs.shader = &vs };
   assert(raster_vs_variant(&cmd, false)->marker == 0);
   assert(raster_vs_variant(&cmd, true)->marker == 1);
   vs.gpu_prerast.vp_scissor_loc = true;
   assert(raster_vs_variant(&cmd, false)->marker == 1);
   cmd.state.gfx.gs.shader = &gs;
   assert(raster_vs_variant(&cmd, false)->marker == 2);
   assert(raster_vs_variant(&cmd, true)->marker == 2);
   return 0;
}
""")

    def test_tiler_flags_follow_generated_raster_variant(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        match = re.search(
            r"set_tiler_idvs_flags\([^)]*\)\n\{\n"
            r"(\s*const struct panvk_shader_variant \*vs\s*=.*?;)",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
struct panvk_shader_variant { int marker; };
struct panvk_cmd_buffer { int unused; };
struct panvk_draw_info { bool gpu_prerast_generated; };
static const struct panvk_shader_variant variants[] = {{0}, {1}};
#define get_hw_vs(cmd) ((void)(cmd), &variants[0])
#define raster_vs_variant(cmd, generated) \
   ((void)(cmd), &variants[!!(generated)])
static int selected(struct panvk_cmd_buffer *cmdbuf,
                    const struct panvk_draw_info *draw)
{
""" + match.group(1) + r"""
   return vs->marker;
}
int main(void)
{
   struct panvk_cmd_buffer cmd = {0};
   struct panvk_draw_info draw = {0};
   assert(selected(&cmd, &draw) == 0);
   draw.gpu_prerast_generated = true;
   assert(selected(&cmd, &draw) == 1);
   return 0;
}
""")

    def test_native_geometry_never_uses_downstream_prerast_split(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        functions = []
        for name in ("gpu_prerast_needed", "gpu_prerast_wanted"):
            match = re.search(
                rf"static bool\n{name}\([^)]*\)\n\{{.*?\n\}}",
                source, re.DOTALL,
            )
            self.assertIsNotNone(match, f"Missing {name}")
            functions.append(match.group())
        for arch in (10, 11, 12, 13, 14):
            with self.subTest(arch=arch):
                run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#define PAN_ARCH """ + str(arch) + r"""
enum { MESA_PRIM_PATCHES = 1, PANVK_GPU_PRERAST_POLY_NONE = 0 };
struct shader { struct { bool has_side_effects; } gpu_prerast; };
struct panvk_cmd_buffer {
   struct { struct {
      struct { struct shader *shader; } gs, vs;
      bool xfb, poly, vp;
   } gfx; } state;
};
struct panvk_draw_info { int prim; bool gpu_prerast_generated; };
#define panvk_per_arch(name) name
#define panvk_prerast_viewport_shader(gfx) ((gfx)->vp)
static bool gpu_prerast_xfb_active(const struct panvk_cmd_buffer *cmd)
{
   return cmd->state.gfx.xfb;
}
static int gpu_prerast_poly_mode(const struct panvk_cmd_buffer *cmd,
                                 const struct panvk_draw_info *draw)
{
   (void)draw;
   return cmd->state.gfx.poly;
}
""" + "\n".join(functions) + r"""
int main(void)
{
   struct shader gs = {0}, vs = { .gpu_prerast.has_side_effects = true };
   struct panvk_cmd_buffer cmd = { .state.gfx.gs.shader = &gs,
                                   .state.gfx.vs.shader = &vs,
                                   .state.gfx.poly = true };
   struct panvk_draw_info draw = {0};
   assert(gpu_prerast_needed(&cmd, &draw) == (PAN_ARCH == 11));
   assert(gpu_prerast_wanted(&cmd, &draw) == (PAN_ARCH == 11));
   cmd.state.gfx.gs.shader = NULL;
   cmd.state.gfx.poly = false;
   assert(!gpu_prerast_needed(&cmd, &draw));
   assert(gpu_prerast_wanted(&cmd, &draw));
   cmd.state.gfx.vp = true;
   assert(gpu_prerast_needed(&cmd, &draw));
   cmd.state.gfx.vp = false;
   cmd.state.gfx.xfb = true;
   assert(gpu_prerast_needed(&cmd, &draw));
   draw.gpu_prerast_generated = true;
   assert(!gpu_prerast_needed(&cmd, &draw));
   assert(!gpu_prerast_wanted(&cmd, &draw));
   return 0;
}
""")

    def test_vertex_side_effects_can_use_prerast_on_v13_and_v14(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_gpu_prerast.c").read_text()
        match = re.search(
            r"bool\npanvk_per_arch\(gpu_prerast_can_lower\)"
            r"\([^)]*\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match, "Missing GPU prerasterization selector")
        for arch in (11, 13, 14):
            with self.subTest(arch=arch):
                run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#define PAN_ARCH """ + str(arch) + r"""
#define PANVK_DEBUG(flag) false
#define panvk_per_arch(name) name
enum {
   MESA_PRIM_POINTS, MESA_PRIM_LINES, MESA_PRIM_LINE_STRIP,
   MESA_PRIM_TRIANGLES, MESA_PRIM_TRIANGLE_STRIP, MESA_PRIM_TRIANGLE_FAN,
   MESA_PRIM_LINES_ADJACENCY, MESA_PRIM_LINE_STRIP_ADJACENCY,
   MESA_PRIM_TRIANGLES_ADJACENCY, MESA_PRIM_TRIANGLE_STRIP_ADJACENCY,
   PANVK_GPU_PRERAST_POLY_NONE
};
struct gs_info { bool kernel_compiled, passthrough_compiled; uint32_t invocations; };
struct panvk_gpu_prerast_shader {
   bool has_side_effects, vp_scissor_loc, lowered_vs_compiled;
   bool passthrough_vs_compiled, polygon_compiled;
   int xfb;
   struct { uint32_t record_stride; } io;
   struct gs_info gs;
};
struct panvk_shader { struct panvk_gpu_prerast_shader gpu_prerast; };
struct panvk_cmd_buffer {
   struct { struct { struct { struct panvk_shader *shader; } gs;
                     struct { bool active; } xfb; } gfx; } state;
};
struct panvk_draw_info {
   struct { uint64_t buffer_dev_addr; uint32_t draw_count; } indirect;
   struct { uint32_t count; } vertex, instance;
   int prim;
};
static int gpu_prerast_poly_mode(const struct panvk_cmd_buffer *cmd,
                                 const struct panvk_draw_info *draw)
{ (void)cmd; (void)draw; return PANVK_GPU_PRERAST_POLY_NONE; }
static bool panvk_gpu_prerast_has_xfb(const int *xfb) { return *xfb != 0; }
static uint32_t panvk_gpu_prerast_record_capacity(uint32_t stride)
{ (void)stride; return 64; }
static uint32_t panvk_gpu_prerast_gs_cap_slots(const struct gs_info *gs)
{ (void)gs; return 64; }
""" + match.group() + r"""
int main(void)
{
   struct panvk_cmd_buffer cmd = {0};
   struct panvk_draw_info draw = {
      .vertex.count = 1, .instance.count = 1, .prim = MESA_PRIM_POINTS,
   };
   struct panvk_gpu_prerast_shader shader = {
      .has_side_effects = true, .lowered_vs_compiled = true,
      .passthrough_vs_compiled = true,
   };
   assert(gpu_prerast_can_lower(&cmd, &draw, &shader));
   shader.lowered_vs_compiled = false;
   assert(!gpu_prerast_can_lower(&cmd, &draw, &shader));
   shader.lowered_vs_compiled = true;
   shader.has_side_effects = false;
   assert(!gpu_prerast_can_lower(&cmd, &draw, &shader));
   return 0;
}
""")

    def test_polygon_mode_prerast_accepts_vertex_side_effects(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_gpu_prerast.c").read_text()
        match = re.search(
            r"bool\npanvk_per_arch\(gpu_prerast_can_lower\)"
            r"\([^)]*\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match, "Missing GPU prerasterization selector")
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#define PAN_ARCH 11
#define PANVK_DEBUG(flag) false
#define panvk_per_arch(name) name
enum {
   MESA_PRIM_POINTS, MESA_PRIM_LINES, MESA_PRIM_LINE_STRIP,
   MESA_PRIM_TRIANGLES, MESA_PRIM_TRIANGLE_STRIP, MESA_PRIM_TRIANGLE_FAN,
   MESA_PRIM_LINES_ADJACENCY, MESA_PRIM_LINE_STRIP_ADJACENCY,
   MESA_PRIM_TRIANGLES_ADJACENCY, MESA_PRIM_TRIANGLE_STRIP_ADJACENCY,
   PANVK_GPU_PRERAST_POLY_NONE, PANVK_GPU_PRERAST_POLY_LINE
};
struct gs_info { bool kernel_compiled, passthrough_compiled; uint32_t invocations; };
struct panvk_gpu_prerast_shader {
   bool has_side_effects, vp_scissor_loc, lowered_vs_compiled;
   bool passthrough_vs_compiled, polygon_compiled;
   struct { uint32_t record_stride; } io;
   struct gs_info gs;
   bool xfb;
};
struct panvk_shader { struct panvk_gpu_prerast_shader gpu_prerast; };
struct panvk_cmd_buffer {
   struct { struct {
      struct { struct panvk_shader *shader; } gs;
      struct { bool active; } xfb;
   } gfx; } state;
};
struct panvk_draw_info {
   struct { uint64_t buffer_dev_addr; uint32_t draw_count; } indirect;
   struct { uint32_t count; } vertex, instance;
   int prim, poly_mode;
};
static int gpu_prerast_poly_mode(const struct panvk_cmd_buffer *cmd,
                                 const struct panvk_draw_info *draw)
{ (void)cmd; return draw->poly_mode; }
static uint32_t panvk_gpu_prerast_record_capacity(uint32_t stride)
{ (void)stride; return 64; }
static uint32_t panvk_gpu_prerast_gs_cap_slots(const struct gs_info *gs)
{ (void)gs; return 64; }
static bool panvk_gpu_prerast_has_xfb(const bool *xfb)
{ return *xfb; }
""" + match.group() + r"""
int main(void)
{
   struct panvk_cmd_buffer cmd = {0};
   struct panvk_draw_info draw = {
      .vertex.count = 1, .instance.count = 1,
      .prim = MESA_PRIM_TRIANGLES, .poly_mode = PANVK_GPU_PRERAST_POLY_LINE,
   };
   struct panvk_gpu_prerast_shader shader = {
      .has_side_effects = true, .lowered_vs_compiled = true,
      .passthrough_vs_compiled = true, .polygon_compiled = true,
   };
   assert(gpu_prerast_can_lower(&cmd, &draw, &shader));
   shader.polygon_compiled = false;
   assert(!gpu_prerast_can_lower(&cmd, &draw, &shader));
   shader.polygon_compiled = true;
   draw.poly_mode = PANVK_GPU_PRERAST_POLY_NONE;
   assert(gpu_prerast_can_lower(&cmd, &draw, &shader));
   shader.has_side_effects = false;
   assert(!gpu_prerast_can_lower(&cmd, &draw, &shader));
   cmd.state.gfx.xfb.active = true;
   shader.xfb = true;
   assert(gpu_prerast_can_lower(&cmd, &draw, &shader));
   shader.lowered_vs_compiled = false;
   assert(!gpu_prerast_can_lower(&cmd, &draw, &shader));
   return 0;
}
""")

    def test_polygon_mode_prerast_does_not_route_native_geometry(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        match = re.search(
            r"static bool\ngpu_prerast_needed\([^)]*\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match, "Missing GPU prerasterization draw selector")
        for arch in (10, 11):
            with self.subTest(arch=arch):
                run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#define PAN_ARCH """ + str(arch) + r"""
#define panvk_per_arch(name) name
enum {
   PANVK_GPU_PRERAST_POLY_NONE, PANVK_GPU_PRERAST_POLY_LINE,
   MESA_PRIM_TRIANGLES, MESA_PRIM_PATCHES
};
struct panvk_shader { int unused; };
struct panvk_cmd_buffer {
   struct { struct {
      struct { struct panvk_shader *shader; } gs;
      bool xfb, viewport;
   } gfx; } state;
};
struct panvk_draw_info { bool gpu_prerast_generated; int poly_mode, prim; };
#define panvk_prerast_viewport_shader(gfx) ((gfx)->viewport)
static __attribute__((unused)) bool
gpu_prerast_xfb_active(const struct panvk_cmd_buffer *cmd)
{ return cmd->state.gfx.xfb; }
static __attribute__((unused)) int
gpu_prerast_poly_mode(const struct panvk_cmd_buffer *cmd,
                      const struct panvk_draw_info *draw)
{ (void)cmd; return draw->poly_mode; }
""" + match.group() + r"""
int main(void)
{
   struct panvk_shader gs = {0};
   struct panvk_cmd_buffer cmd = { .state.gfx.gs.shader = &gs };
   struct panvk_draw_info draw = { .poly_mode = PANVK_GPU_PRERAST_POLY_LINE };
   assert(gpu_prerast_needed(&cmd, &draw) == (PAN_ARCH == 11));
   cmd.state.gfx.xfb = true;
   assert(gpu_prerast_needed(&cmd, &draw) == (PAN_ARCH == 11));
   cmd.state.gfx.gs.shader = NULL;
   assert(gpu_prerast_needed(&cmd, &draw));
   draw.poly_mode = PANVK_GPU_PRERAST_POLY_NONE;
   assert(gpu_prerast_needed(&cmd, &draw));
   cmd.state.gfx.xfb = false;
   assert(!gpu_prerast_needed(&cmd, &draw));
   cmd.state.gfx.viewport = true;
   assert(gpu_prerast_needed(&cmd, &draw));
   cmd.state.gfx.viewport = false;
   draw.prim = MESA_PRIM_PATCHES;
   assert(gpu_prerast_needed(&cmd, &draw) == (PAN_ARCH == 11));
   draw.gpu_prerast_generated = true;
   assert(!gpu_prerast_needed(&cmd, &draw));
   return 0;
}
""")

    def test_dynamic_polygon_mode_requests_prerast_variant(self):
        source = (MESA / "src/panfrost/vulkan/panvk_vX_shader.c").read_text()
        match = re.search(
            r"const bool dyn_polygon_mode\s*=.*?;"
            r"\s*const bool want_prerast\s*=.*?;",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match, "Missing dynamic polygon-mode prerast selection")
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#define PAN_ARCH 11
#define PANVK_DEBUG(flag) false
#define BITSET_TEST(set, bit) (((set) >> (bit)) & 1u)
enum {
   MESA_VK_DYNAMIC_RS_POLYGON_MODE, VK_SHADER_STAGE_GEOMETRY_BIT = 1,
   VK_SHADER_STAGE_TESSELLATION_CONTROL_BIT = 2,
   VK_POLYGON_MODE_FILL, VK_POLYGON_MODE_LINE
};
struct rs_state { int polygon_mode; };
struct pipeline_state { struct rs_state *rs; unsigned dynamic; };
struct panvk_device {
   struct { struct { bool fillModeNonSolid; } enabled_features; } vk;
};
struct nir_shader { bool xfb_info; struct { bool writes_memory; } info; };
struct shader_info { unsigned next_stage_mask; struct nir_shader *nir; };
static bool compile_prerast_variant(
   const struct panvk_device *dev, const struct pipeline_state *state,
   const struct shader_info *info)
{
""" + match.group() + r"""
   return want_prerast;
}
int main(void)
{
   struct rs_state rs = { .polygon_mode = VK_POLYGON_MODE_FILL };
   struct pipeline_state state = { .rs = &rs, .dynamic = 1u };
   struct panvk_device dev = { .vk.enabled_features.fillModeNonSolid = true };
   struct nir_shader nir = {0};
   struct shader_info info = { .nir = &nir };
   assert(compile_prerast_variant(&dev, &state, &info));
   state.dynamic = 0;
   assert(!compile_prerast_variant(&dev, &state, &info));
   rs.polygon_mode = VK_POLYGON_MODE_LINE;
   assert(compile_prerast_variant(&dev, &state, &info));
   dev.vk.enabled_features.fillModeNonSolid = false;
   assert(!compile_prerast_variant(&dev, &state, &info));
   info.next_stage_mask = VK_SHADER_STAGE_GEOMETRY_BIT;
   assert(compile_prerast_variant(&dev, &state, &info));
   info.next_stage_mask = VK_SHADER_STAGE_TESSELLATION_CONTROL_BIT;
   assert(compile_prerast_variant(&dev, &state, &info));
   info.next_stage_mask = 0;
   nir.xfb_info = true;
   assert(compile_prerast_variant(&dev, &state, &info));
   nir.xfb_info = false;
   nir.info.writes_memory = true;
   assert(compile_prerast_variant(&dev, &state, &info));
   return 0;
}
""")

    def test_polygon_mode_indirect_draw_clears_unwritten_params(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        match = re.search(
            r"if \(poly_mode != PANVK_GPU_PRERAST_POLY_NONE\) \{"
            r".*?cs_store32\(compute, value, draw_params, i \* 4\);.*?\n   \}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match, "Missing polygon indirect-parameter initialization")
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
enum { PANVK_GPU_PRERAST_POLY_NONE, PANVK_GPU_PRERAST_POLY_LINE };
struct cs_index { unsigned reg; };
struct cs_builder { uint64_t regs[4]; };
static void panvk_cs_move_addr64(struct cs_builder *b, struct cs_index dst,
                                uint64_t addr)
{ b->regs[dst.reg] = addr; }
static void cs_move32_to(struct cs_builder *b, struct cs_index dst, uint32_t v)
{ b->regs[dst.reg] = v; }
static void cs_store32(struct cs_builder *b, struct cs_index value,
                       struct cs_index addr, unsigned offset)
{
   uint32_t v = b->regs[value.reg];
   memcpy((void *)(uintptr_t)(b->regs[addr.reg] + offset), &v, sizeof(v));
}
int main(void)
{
   uint32_t params[5] = {1, 2, 3, 4, 5};
   struct cs_builder builder = {0};
   struct cs_builder *compute = &builder;
   const struct cs_index draw_params = {0}, value = {2};
   const uint64_t poly_draw = (uintptr_t)params;
   int poly_mode = PANVK_GPU_PRERAST_POLY_LINE;
""" + match.group() + r"""
   for (unsigned i = 0; i < 5; i++)
      assert(params[i] == 0);
   for (unsigned i = 0; i < 5; i++)
      params[i] = i + 1;
   poly_mode = PANVK_GPU_PRERAST_POLY_NONE;
""" + match.group() + r"""
   for (unsigned i = 0; i < 5; i++)
      assert(params[i] == i + 1);
   return 0;
}
""")

    def test_native_geometry_skips_gpu_chunk_capacity(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        match = re.search(
            r"static bool\ngpu_prerast_chunk_wanted\([^)]*\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match, "Missing GPU chunk selector")
        for arch in (10, 11, 12, 13):
            with self.subTest(arch=arch):
                run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#define PAN_ARCH """ + str(arch) + r"""
#define PANLIB_CHUNK_MAX_INSTANCES 2048u
#define PANLIB_GS_ADJ_MIN_VERTS 10u
enum { MESA_PRIM_TRIANGLE_FAN = 1, MESA_PRIM_TRIANGLE_STRIP_ADJACENCY };
struct panvk_cmd_buffer { struct { struct { struct { void *shader; } gs; } gfx; } state; };
struct panvk_draw_info {
   int prim;
   struct { uint64_t buffer_dev_addr; } indirect;
   struct { uint32_t count; } vertex, instance;
   struct { uint32_t index_size; bool restart_enable; } index;
};
static unsigned capacity_calls, fan_calls;
static bool fan_enabled;
static uint32_t gpu_prerast_max_verts(const struct panvk_cmd_buffer *cmd)
{
   capacity_calls++;
   assert(PAN_ARCH == 11 || !cmd->state.gfx.gs.shader);
   return 64;
}
static __attribute__((unused)) uint32_t
gpu_prerast_chunk_max_verts(const struct panvk_cmd_buffer *cmd,
                            const struct panvk_draw_info *draw)
{
   (void)draw;
   return gpu_prerast_max_verts(cmd);
}
static bool gpu_prerast_chunkable(int prim)
{ return prim != MESA_PRIM_TRIANGLE_FAN; }
static inline bool gpu_prerast_fan_chunks(const struct panvk_cmd_buffer *cmd,
                                          const struct panvk_draw_info *draw)
{ (void)cmd; (void)draw; fan_calls++; return fan_enabled; }
static void panlib_chunk_topology(int prim, uint32_t *align,
                                  uint32_t *overlap, uint32_t *div)
{
   (void)prim;
   *align = 1;
   *overlap = 0;
   *div = 1;
}
""" + match.group() + r"""
int main(void)
{
   int gs;
   struct panvk_cmd_buffer cmd = { .state.gfx.gs.shader = &gs };
   struct panvk_draw_info draw = { .indirect.buffer_dev_addr = 1 };
   assert(gpu_prerast_chunk_wanted(&cmd, &draw) == (PAN_ARCH == 11));
   assert(capacity_calls == (PAN_ARCH == 11));
   cmd.state.gfx.gs.shader = NULL;
   capacity_calls = 0;
   assert(gpu_prerast_chunk_wanted(&cmd, &draw));
   assert(capacity_calls == 1);
   draw.prim = MESA_PRIM_TRIANGLE_FAN;
   fan_enabled = true;
   capacity_calls = fan_calls = 0;
   assert(gpu_prerast_chunk_wanted(&cmd, &draw));
   assert(capacity_calls == 1 && fan_calls == 1);
   fan_enabled = false;
   assert(!gpu_prerast_chunk_wanted(&cmd, &draw));
   cmd.state.gfx.gs.shader = &gs;
   capacity_calls = fan_calls = 0;
   fan_enabled = true;
   assert(gpu_prerast_chunk_wanted(&cmd, &draw) == (PAN_ARCH == 11));
   assert(capacity_calls == (PAN_ARCH == 11));
   assert(fan_calls == (PAN_ARCH == 11));
   return 0;
}
""")

    def test_cpu_split_preserves_original_draw_when_prerast_cannot_lower(self):
        draw_source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        lower_source = (MESA / "src/panfrost/vulkan/csf/panvk_gpu_prerast.c").read_text()
        patterns = (
            (lower_source, r"bool\npanvk_per_arch\(gpu_prerast_can_lower\)"
             r"\([^)]*\)\n\{.*?\n\}"),
            (draw_source, r"static bool\ngpu_prerast_lowers\([^)]*\)\n\{.*?\n\}"),
            (draw_source, r"static void\ngpu_prerast_draw_split\([^)]*\)\n\{.*?\n\}"),
            (draw_source, r"static bool\ngpu_prerast_split\([^)]*\)\n\{.*?\n\}"),
        )
        functions = []
        for source, pattern in patterns:
            match = re.search(pattern, source, re.DOTALL)
            self.assertIsNotNone(match, pattern)
            functions.append(match.group())
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#define PAN_ARCH 11
#define PANVK_DEBUG(flag) false
#define panvk_per_arch(name) name
#define PANLIB_CHUNK_MAX_INSTANCES 2048u
#define PANLIB_GS_ADJ_MIN_VERTS 10u
#define VK_ERROR_UNKNOWN -13
#define mesa_loge(...) ((void)0)
#define MIN2(a, b) ((a) < (b) ? (a) : (b))
enum {
   MESA_PRIM_POINTS, MESA_PRIM_LINES, MESA_PRIM_LINE_STRIP,
   MESA_PRIM_TRIANGLES, MESA_PRIM_TRIANGLE_STRIP, MESA_PRIM_TRIANGLE_FAN,
   MESA_PRIM_LINES_ADJACENCY, MESA_PRIM_LINE_STRIP_ADJACENCY,
   MESA_PRIM_TRIANGLES_ADJACENCY, MESA_PRIM_TRIANGLE_STRIP_ADJACENCY,
   MESA_PRIM_PATCHES, PANVK_GPU_PRERAST_POLY_NONE
};
struct gs_info { bool kernel_compiled, passthrough_compiled; uint32_t invocations; };
struct panvk_gpu_prerast_shader {
   bool has_side_effects, vp_scissor_loc, lowered_vs_compiled;
   bool passthrough_vs_compiled, polygon_compiled;
   int xfb;
   struct { uint32_t record_stride; } io;
   struct gs_info gs;
};
struct panvk_shader { struct panvk_gpu_prerast_shader gpu_prerast; };
struct panvk_cmd_buffer {
   struct { int error; } vk;
   struct {
      struct {
         struct { struct panvk_shader *shader; } vs, gs;
         struct { bool active; } xfb;
      } gfx;
      uint32_t gpu_prerast_inst_base;
   } state;
};
static __attribute__((unused)) void
vk_command_buffer_set_error(void *vk, int error)
{ (void)vk; (void)error; }
struct panvk_draw_info {
   struct { uint64_t buffer_dev_addr; uint32_t draw_count, draw_index, stride; } indirect;
   struct { uint32_t count, base; } vertex, instance;
   struct { uint32_t index_size, offset; bool restart_enable; } index;
   uint32_t gpu_prerast_prim_base;
   int prim;
};
static int gpu_prerast_poly_mode(const struct panvk_cmd_buffer *cmd,
                                 const struct panvk_draw_info *draw)
{ (void)cmd; (void)draw; return PANVK_GPU_PRERAST_POLY_NONE; }
static bool panvk_gpu_prerast_has_xfb(const int *xfb) { return *xfb != 0; }
static uint32_t panvk_gpu_prerast_record_capacity(uint32_t stride)
{ (void)stride; return 8; }
static uint32_t panvk_gpu_prerast_gs_cap_slots(const struct gs_info *gs)
{ (void)gs; return 8; }
static bool gpu_prerast_chunk_wanted(const struct panvk_cmd_buffer *cmd,
                                     const struct panvk_draw_info *draw)
{ (void)cmd; (void)draw; return false; }
static uint32_t gpu_prerast_max_verts(const struct panvk_cmd_buffer *cmd)
{ (void)cmd; return 8; }
static bool gpu_prerast_fan_chunks(const struct panvk_cmd_buffer *cmd,
                                   const struct panvk_draw_info *draw)
{ (void)cmd; (void)draw; return false; }
static bool gpu_prerast_chunkable(int prim) { return prim == MESA_PRIM_POINTS; }
static bool gpu_prerast_needed(const struct panvk_cmd_buffer *cmd,
                               const struct panvk_draw_info *draw)
{ (void)cmd; (void)draw; return false; }
static unsigned fan_splits, unhandled, emitted;
static uint32_t bases[16], offsets[16], counts[16];
static bool gpu_prerast_split_fan(struct panvk_cmd_buffer *cmd,
                                  const struct panvk_draw_info *draw, uint32_t max)
{ (void)cmd; (void)draw; (void)max; fan_splits++; return true; }
static void panlib_chunk_topology(int prim, uint32_t *align,
                                  uint32_t *overlap, uint32_t *div)
{ (void)prim; *align = 1; *overlap = 0; *div = 1; }
#define gpu_prerast_unhandled(...) (++unhandled)
static void panvk_cmd_draw(struct panvk_cmd_buffer *cmd, struct panvk_draw_info draw)
{
   assert(emitted < 16);
   bases[emitted] = draw.instance.base;
   offsets[emitted] = cmd->state.gpu_prerast_inst_base;
   counts[emitted++] = draw.instance.count;
}
""" + "\n".join(functions) + r"""
int main(void)
{
   struct panvk_shader vs = {
      .gpu_prerast.has_side_effects = true,
      .gpu_prerast.passthrough_vs_compiled = true,
   };
   struct panvk_cmd_buffer cmd = { .state.gfx.vs.shader = &vs };
   struct panvk_draw_info draw = {
      .prim = MESA_PRIM_POINTS, .vertex.count = 3,
      .instance.count = 6, .instance.base = 7,
   };
   struct panvk_draw_info probe = draw;
   probe.vertex.count = probe.instance.count = 1;
   assert(!gpu_prerast_lowers(&cmd, &probe));

   /* Missing lowering must leave the entire draw for IDVS, not split it
    * into draws with different BaseInstance and divisor semantics. */
   assert(!gpu_prerast_split(&cmd, &draw));
   assert(!emitted && draw.instance.base == 7 && draw.instance.count == 6);
   vs.gpu_prerast.lowered_vs_compiled = true;
   vs.gpu_prerast.passthrough_vs_compiled = false;
   assert(!gpu_prerast_split(&cmd, &draw) && !emitted);
   vs.gpu_prerast.passthrough_vs_compiled = true;
   assert(gpu_prerast_split(&cmd, &draw) && emitted == 3);
   for (unsigned i = 0; i < emitted; i++) {
      assert(bases[i] == 7 && offsets[i] == 2 * i && counts[i] == 2);
   }
   assert(cmd.state.gpu_prerast_inst_base == 0 && !unhandled);

   emitted = 0;
   draw.prim = MESA_PRIM_TRIANGLE_FAN;
   draw.vertex.count = 20;
   vs.gpu_prerast.lowered_vs_compiled = false;
   assert(!gpu_prerast_split(&cmd, &draw) && !fan_splits && !emitted);
   vs.gpu_prerast.lowered_vs_compiled = true;
   assert(gpu_prerast_split(&cmd, &draw) && fan_splits == 1);

   /* Indirect tessellation uses a separate lowering path and must retain
    * its existing per-draw split even without a prerast VS variant. */
   draw.prim = MESA_PRIM_PATCHES;
   draw.indirect.buffer_dev_addr = 16;
   draw.indirect.draw_count = 3;
   draw.indirect.stride = 16;
   vs.gpu_prerast.lowered_vs_compiled = false;
   assert(gpu_prerast_split(&cmd, &draw) && emitted == 3);
   return 0;
}
""")

    def test_unlowerable_split_fails_instead_of_changing_base_instance(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        match = re.search(
            r"if \(cmdbuf->state\.gpu_prerast_inst_base && "
            r"!draw\.gpu_prerast_generated &&.*?\n   \}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match, "Missing split fallback")
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
enum { MESA_PRIM_POINTS, MESA_PRIM_PATCHES, VK_ERROR_UNKNOWN = -1 };
struct panvk_cmd_buffer {
   struct { uint32_t gpu_prerast_inst_base; } state;
   struct { int error; } vk;
   bool can_lower;
};
struct panvk_draw_info {
   bool gpu_prerast_generated;
   int prim;
   struct { uint32_t base; } instance;
};
static unsigned errors;
#define mesa_loge(...) (++errors)
static bool gpu_prerast_lowers(const struct panvk_cmd_buffer *cmd,
                               const struct panvk_draw_info *draw)
{ (void)draw; return cmd->can_lower; }
static inline void vk_command_buffer_set_error(void *vk, int error)
{ ((struct panvk_cmd_buffer *)((char *)vk - __builtin_offsetof(
      struct panvk_cmd_buffer, vk)))->vk.error = error; }
static void check_fallback(struct panvk_cmd_buffer *cmdbuf,
                           struct panvk_draw_info *result)
{
   struct panvk_draw_info draw = *result;
""" + match.group() + r"""
   *result = draw;
}
int main(void)
{
   struct panvk_cmd_buffer cmd = { .state.gpu_prerast_inst_base = 2 };
   struct panvk_draw_info draw = { .prim = MESA_PRIM_POINTS, .instance.base = 7 };
   check_fallback(&cmd, &draw);
   assert(cmd.vk.error == VK_ERROR_UNKNOWN && errors == 1);
   assert(draw.instance.base == 7 && cmd.state.gpu_prerast_inst_base == 2);

   cmd.vk.error = 0;
   cmd.can_lower = true;
   check_fallback(&cmd, &draw);
   assert(!cmd.vk.error && errors == 1 && draw.instance.base == 7);
   cmd.can_lower = false;
   draw.gpu_prerast_generated = true;
   check_fallback(&cmd, &draw);
   assert(!cmd.vk.error && errors == 1);
   draw.gpu_prerast_generated = false;
   cmd.state.gpu_prerast_inst_base = 0;
   check_fallback(&cmd, &draw);
   assert(!cmd.vk.error && errors == 1);
   return 0;
}
""")

    def test_gpu_chunk_capacity_handles_uncompiled_geometry(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        match = re.search(
            r"static uint32_t\ngpu_prerast_max_verts\([^)]*\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match, "Missing GPU chunk capacity")
        run_c(r"""
#include <assert.h>
#include <stdint.h>
#define MIN2(a, b) ((a) < (b) ? (a) : (b))
struct gs_info { uint32_t invocations, slots; };
struct panvk_shader {
   struct { struct { uint32_t record_stride; } io; struct gs_info gs; }
      gpu_prerast;
};
struct panvk_cmd_buffer {
   struct { struct { struct { struct panvk_shader *shader; } vs, gs; } gfx; } state;
};
static uint32_t panvk_gpu_prerast_record_capacity(uint32_t stride)
{
   return stride ? 64 : 0;
}
static uint32_t panvk_gpu_prerast_gs_cap_slots(const struct gs_info *gs)
{
   return gs->slots;
}
""" + match.group() + r"""
int main(void)
{
   struct panvk_shader vs = { .gpu_prerast.io.record_stride = 16 };
   struct panvk_shader gs = {0};
   struct panvk_cmd_buffer cmd = { .state.gfx.vs.shader = &vs,
                                   .state.gfx.gs.shader = &gs };
   assert(gpu_prerast_max_verts(&cmd) == 0);
   gs.gpu_prerast.gs.slots = 80;
   gs.gpu_prerast.gs.invocations = 4;
   assert(gpu_prerast_max_verts(&cmd) == 20);
   cmd.state.gfx.gs.shader = 0;
   assert(gpu_prerast_max_verts(&cmd) == 64);
   return 0;
}
""")

    def test_gpu_chunk_planner_preserves_restart_and_instance_ranges(self):
        helper = (MESA / "src/panfrost/libpan/draw_helper.cl").read_text()
        header = (MESA / "src/panfrost/libpan/tess_draw.h").read_text()
        enums = (MESA / "src/compiler/shader_enums.h").read_text()
        primitive = re.search(
            r"enum ENUM_PACKED mesa_prim\s*\{.*?\};", enums, re.DOTALL,
        )
        count = re.search(
            r"static inline unsigned\nu_decomposed_prims_for_vertices"
            r"\([^)]*\)\n\{.*?\n\}", enums, re.DOTALL,
        )
        topology = re.search(
            r"static inline void\npanlib_chunk_topology\([^)]*\)\n\{.*?\n\}",
            header, re.DOTALL,
        )
        state = re.search(
            r"struct panlib_chunk_draw \{.*?\} PACKED;", header, re.DOTALL,
        )
        adj_flags = re.search(
            r"enum panlib_gs_adj_flags \{.*?\};", header, re.DOTALL,
        )
        self.assertTrue(all((primitive, count, topology, state)))
        start = helper.index("KERNEL(1)\npanlib_chunk_setup")
        step = helper.index("panlib_chunk_step(", start)
        end = helper.index("\n}\n", step) + 3
        kernels = helper[start:end].replace(
            "local uint32_t tmp[4 * CHUNK_WG];",
            "static uint32_t tmp[4 * CHUNK_WG];",
        )
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <pthread.h>
#include <stdlib.h>
#define global
#define constant const
#define local
#define KERNEL(n) static void
#define PACKED __attribute__((packed))
#define ENUM_PACKED
#define PANLIB_CHUNK_MAX_INSTANCES 2048u
#define atomic_uint uint32_t
#define atomic_fetch_add(p, v) __atomic_fetch_add((p), (v), __ATOMIC_RELAXED)
#define min(a, b) ((a) < (b) ? (a) : (b))
#define max(a, b) ((a) > (b) ? (a) : (b))
#define debug_printf(...) ((void)0)
#define CLK_LOCAL_MEM_FENCE 1
#define CLK_GLOBAL_MEM_FENCE 2
static pthread_barrier_t group_barrier;
static _Thread_local struct { uint32_t x; } cl_local_id;
#define barrier(flags) do { \
   (void)(flags); \
   int ret = pthread_barrier_wait(&group_barrier); \
   if (ret != 0 && ret != PTHREAD_BARRIER_SERIAL_THREAD) abort(); \
} while (0)
""" + primitive.group() + "\n" + count.group() + "\n" + topology.group()
              + "\n" + (adj_flags.group() if adj_flags else "") + "\n"
              + state.group() + "\n" + kernels + r"""
struct launch_args { struct panlib_chunk_draw *c; uint32_t id; };
static void *launch_thread(void *ptr)
{
   struct launch_args *args = ptr;
   cl_local_id.x = args->id;
   panlib_chunk_step(args->c);
   return NULL;
}
static void step(struct panlib_chunk_draw *c)
{
   pthread_t threads[CHUNK_WG];
   struct launch_args args[CHUNK_WG];
   pthread_attr_t attr;
   if (pthread_barrier_init(&group_barrier, NULL, CHUNK_WG) ||
       pthread_attr_init(&attr) || pthread_attr_setstacksize(&attr, 65536))
      abort();
   for (uint32_t i = 0; i < CHUNK_WG; i++) {
      args[i] = (struct launch_args){c, i};
      if (pthread_create(&threads[i], &attr, launch_thread, &args[i]))
         abort();
   }
   for (uint32_t i = 0; i < CHUNK_WG; i++)
      if (pthread_join(threads[i], NULL))
         abort();
   pthread_attr_destroy(&attr);
   pthread_barrier_destroy(&group_barrier);
}
int main(void)
{
   uint32_t indices[] = {99, 99, 0, 1, 2, UINT32_MAX,
                         3, 4, 5, 6, 7, 8, 9, 10, UINT32_MAX};
   uint32_t query = 0;
   uint32_t input[] = {13, 2, 2, 17, 29};
   struct panlib_chunk_draw c = {
      .index_buffer = (uintptr_t)indices, .prims_generated = (uintptr_t)&query,
      .indexed = 1, .index_size = 4, .index_count_el = 15, .restart = 1,
      .prim = MESA_PRIM_TRIANGLE_STRIP, .max_verts = 6, .view_count = 2,
   };
   panlib_chunk_setup(&c, input, NULL, 0);
   const uint32_t starts[] = {2, 6, 10};
   const uint32_t sizes[] = {3, 6, 4};
   const uint32_t bases[] = {0, 1, 5};
   for (uint32_t inst = 0; inst < 2; inst++) {
      for (uint32_t i = 0; i < 3; i++) {
         step(&c);
         assert(c.draw[0] == sizes[i] && c.draw[1] == 1);
         assert(c.draw[2] == starts[i] && c.draw[3] == 17 && c.draw[4] == 29);
         assert(c.chunk_vertex == 0 && c.chunk_instance == inst);
         assert(c.prim_base == bases[i]);
         assert(c.more == (inst != 1 || i != 2));
      }
   }
   assert(query == 28);

   uint32_t nonindexed[] = {3, 5000, 5, 13, 0};
   c = (struct panlib_chunk_draw){
      .prim = MESA_PRIM_TRIANGLES, .max_verts = 10000, .view_count = 1,
   };
   panlib_chunk_setup(&c, nonindexed, NULL, 0);
   const uint32_t inst_start[] = {0, 2048, 4096};
   const uint32_t inst_count[] = {2048, 2048, 904};
   for (uint32_t i = 0; i < 3; i++) {
      step(&c);
      assert(c.draw[0] == 3 && c.draw[1] == inst_count[i]);
      assert(c.draw[2] == 5 && c.draw[3] == 13);
      assert(c.chunk_vertex == 0 && c.chunk_instance == inst_start[i]);
      assert(c.more == (i != 2));
   }

   const uint32_t caps[] = {2, 3000};
   for (unsigned j = 0; j < 2; j++) {
      uint32_t instances = j ? 5000 : 5;
      uint32_t limit = j ? 2048 : 2;
      uint32_t input_cap[] = {3, instances, 5, 13, 0};
      c = (struct panlib_chunk_draw){
         .prim = MESA_PRIM_TRIANGLES, .max_verts = 10000, .view_count = 1,
         .max_insts = caps[j],
      };
      panlib_chunk_setup(&c, input_cap, NULL, 0);
      for (uint32_t cursor = 0; cursor < instances;) {
         uint32_t count = min(limit, instances - cursor);
         step(&c);
         assert(c.draw[1] == count && c.chunk_instance == cursor);
         cursor += count;
         assert(c.more == (cursor < instances));
      }
   }

   uint32_t count_buffer[] = {1};
   panlib_chunk_setup(&c, nonindexed, count_buffer, 1);
   step(&c);
   assert(c.draw[0] == 0 && c.draw[1] == 0 && !c.more);

   uint32_t many[700];
   for (uint32_t i = 0; i < 700; i++)
      many[i] = i;
   many[255] = many[256] = many[500] = UINT32_MAX;
   uint32_t large_input[] = {700, 1, 0, 0, 0};
   query = 0;
   c = (struct panlib_chunk_draw){
      .index_buffer = (uintptr_t)many, .prims_generated = (uintptr_t)&query,
      .indexed = 1, .index_size = 4, .index_count_el = 700, .restart = 1,
      .prim = MESA_PRIM_TRIANGLE_STRIP, .max_verts = 700, .view_count = 1,
   };
   panlib_chunk_setup(&c, large_input, NULL, 0);
   step(&c);
   assert(c.draw[0] == 700 && c.draw[1] == 1 && !c.more);
   assert(query == 691);
   return 0;
}
""", cc_args=("-pthread",))

    def test_fused_tessellation_matches_separate_passes(self):
        helper = (MESA / "src/panfrost/libpan/draw_helper.cl").read_text()
        fast = (MESA / "src/panfrost/libpan/tess_fast.cl").read_text()
        stats_start = helper.index("static inline void\npstats_add(")
        stats_end = helper.index("\n}\n", stats_start) + 3
        old_start = helper.index("KERNEL(64)\npanlib_tessellate(")
        old_end = helper.index("\n}\n", helper.index("panlib_tess_draw(", old_start)) + 3
        fast_start = fast.index("static inline void\ntess_pstats_add(")
        fast_end = fast.index("\n}\n", fast.index("panlib_tess_count_draw(", fast_start)) + 3
        fused = fast[fast_start:fast_end].replace(
            "local uint32_t scan[TESS_FUSE_WG];",
            "static uint32_t scan[TESS_FUSE_WG];",
        )
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>
#define global
#define constant const
#define local
#define KERNEL(n) static void
#define atomic_uint uint32_t
#define atomic_fetch_add(p, v) __atomic_fetch_add((p), (v), __ATOMIC_RELAXED)
#define min(a, b) ((a) < (b) ? (a) : (b))
#define max(a, b) ((a) > (b) ? (a) : (b))
#define CLK_LOCAL_MEM_FENCE 1
#define CLK_GLOBAL_MEM_FENCE 2
static pthread_barrier_t group_barrier;
static _Thread_local struct { uint32_t x; } cl_local_id, cl_global_id;
#define barrier(flags) do { \
   (void)(flags); \
   int ret = pthread_barrier_wait(&group_barrier); \
   if (ret != 0 && ret != PTHREAD_BARRIER_SERIAL_THREAD) abort(); \
} while (0)
enum poly_tess_mode { POLY_TESS_MODE_COUNT, POLY_TESS_MODE_WITH_COUNTS };
struct poly_tess_params {
   uint32_t *counts, *index_buffer;
   uint32_t nr_patches, ccw, points_mode;
};
struct panlib_tess_draw {
   struct poly_tess_params p;
   uint32_t new_chunk, chunk_patches, verts_per_prim, range;
   uint32_t idx_total, idx_cursor, draw[5], gs_prim_base, prims_done, more;
   uint64_t next_patch, total_patches;
};
static void tess_process(const struct poly_tess_params *p, uint32_t patch,
                         enum poly_tess_mode mode, uint32_t vpp)
{
   vpp = p->points_mode ? 1 : vpp;
   if (mode == POLY_TESS_MODE_COUNT) {
      p->counts[patch] = (1 + patch % 4) * vpp;
   } else {
      uint32_t start = patch ? p->counts[patch - 1] : 0;
      for (uint32_t i = start; i < p->counts[patch]; i++)
         p->index_buffer[i] = 100 * patch + i - start;
      if ((p->ccw & 2) && vpp == 3) {
         for (uint32_t i = start; i + 2 < p->counts[patch]; i += 3) {
            uint32_t tmp = p->index_buffer[i + 1];
            p->index_buffer[i + 1] = p->index_buffer[i + 2];
            p->index_buffer[i + 2] = tmp;
         }
      }
   }
}
static void poly_tess_tri_process(const struct poly_tess_params *p, uint32_t i,
                                  enum poly_tess_mode m) { tess_process(p, i, m, 3); }
static void poly_tess_quad_process(const struct poly_tess_params *p, uint32_t i,
                                   enum poly_tess_mode m) { tess_process(p, i, m, 3); }
static void poly_tess_isoline_process(const struct poly_tess_params *p, uint32_t i,
                                      enum poly_tess_mode m) { tess_process(p, i, m, 2); }
""" + helper[stats_start:stats_end] + "\n" + helper[old_start:old_end] + "\n"
              + fused + r"""
struct launch_args {
   struct panlib_tess_draw *t;
   uint32_t *invs, *prims, *generated;
   uint32_t id, gen, domain;
};
static void *launch_thread(void *arg)
{
   struct launch_args *a = arg;
   cl_local_id.x = a->id;
   panlib_tess_count_draw(a->t, &a->t->p, a->invs, a->prims,
                          a->generated, a->gen, a->domain);
   return NULL;
}
static void fused_step(struct panlib_tess_draw *t, uint32_t *invs,
                       uint32_t *prims, uint32_t *generated,
                       uint32_t gen, uint32_t domain)
{
   pthread_t threads[TESS_FUSE_WG];
   struct launch_args args[TESS_FUSE_WG];
   pthread_attr_t attr;
   if (pthread_barrier_init(&group_barrier, NULL, TESS_FUSE_WG) ||
       pthread_attr_init(&attr) || pthread_attr_setstacksize(&attr, 65536))
      abort();
   for (uint32_t i = 0; i < TESS_FUSE_WG; i++) {
      args[i] = (struct launch_args){t, invs, prims, generated, i, gen, domain};
      if (pthread_create(&threads[i], &attr, launch_thread, &args[i]))
         abort();
   }
   for (uint32_t i = 0; i < TESS_FUSE_WG; i++)
      if (pthread_join(threads[i], NULL))
         abort();
   pthread_attr_destroy(&attr);
   pthread_barrier_destroy(&group_barrier);
}
static void compare(uint32_t n, uint32_t domain, uint32_t gen,
                    bool points, uint32_t winding)
{
   uint32_t old_counts[512] = {0}, new_counts[512] = {0};
   uint32_t old_indices[8192] = {0}, new_indices[8192] = {0};
   uint32_t old_invs[2] = {UINT32_MAX - 7, 4}, new_invs[2] = {UINT32_MAX - 7, 4};
   uint32_t old_prims[2] = {UINT32_MAX - 7, 9}, new_prims[2] = {UINT32_MAX - 7, 9};
   uint32_t old_generated = 13, new_generated = 13;
   uint32_t vpp = points ? 1 : domain == 2 ? 2 : 3;
   struct panlib_tess_draw old = {
      .p = {old_counts, old_indices, n, winding != 0, points},
      .new_chunk = 1, .chunk_patches = n, .verts_per_prim = vpp,
      .range = 4 * vpp, .prims_done = 7, .next_patch = n,
      .total_patches = n + 1,
   };
   struct panlib_tess_draw new = old;
   new.p.counts = new_counts;
   new.p.index_buffer = new_indices;
   new.p.ccw = winding;

   for (cl_global_id.x = 0; cl_global_id.x < n; cl_global_id.x++)
      panlib_tessellate(&old.p, domain, POLY_TESS_MODE_COUNT);
   panlib_tess_draw(&old, old_invs, old_prims, &old_generated);
   for (cl_global_id.x = 0; cl_global_id.x < n; cl_global_id.x++)
      panlib_tessellate(&old.p, domain, POLY_TESS_MODE_WITH_COUNTS);

   fused_step(&new, new_invs, new_prims, &new_generated, gen, domain);
   if (!gen) {
      for (cl_global_id.x = 0; cl_global_id.x < n; cl_global_id.x++)
         panlib_tess_gen(&new.p, domain);
   }
   assert(!memcmp(old_counts, new_counts, sizeof(old_counts)));
   assert(!memcmp(old_indices, new_indices, sizeof(old_indices)));
   assert(!memcmp(old.draw, new.draw, sizeof(old.draw)));
   assert(old.idx_total == new.idx_total && old.idx_cursor == new.idx_cursor);
   assert(old.gs_prim_base == new.gs_prim_base && old.prims_done == new.prims_done);
   assert(old.more == new.more && old_generated == new_generated);
   assert(!memcmp(old_invs, new_invs, sizeof(old_invs)));
   assert(!memcmp(old_prims, new_prims, sizeof(old_prims)));

   old.new_chunk = new.new_chunk = 0;
   old.p.nr_patches = new.p.nr_patches = 0;
   panlib_tess_draw(&old, old_invs, old_prims, &old_generated);
   fused_step(&new, new_invs, new_prims, &new_generated, gen, domain);
   assert(!memcmp(old.draw, new.draw, sizeof(old.draw)));
   assert(old.idx_cursor == new.idx_cursor && old.more == new.more);
   assert(old.prims_done == new.prims_done && old_generated == new_generated);
   assert(!memcmp(old_invs, new_invs, sizeof(old_invs)));
}
int main(void)
{
   const uint32_t sizes[] = {0, 1, 63, 64, 65, 507};
   for (uint32_t d = 0; d < 3; d++)
      for (uint32_t g = 0; g < 2; g++)
         for (uint32_t i = 0; i < sizeof(sizes) / sizeof(sizes[0]); i++)
            for (uint32_t p = 0; p < 2; p++)
               for (uint32_t w = 0; w < 3; w++)
                  compare(sizes[i], d, g, p, w);
   return 0;
}
""", cc_args=("-pthread",))

    def test_tessellation_inline_winding_preserves_provoking_vertex(self):
        helper = (MESA / "src/poly/cl/tessellator.h").read_text()
        draw = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        device = (MESA / "src/panfrost/vulkan/panvk_vX_device.c").read_text()
        triangle = re.search(
            r"static inline void\nDefineTriangle\([^)]*\)\n\{.*?\n\}",
            helper, re.DOTALL,
        )
        self.assertIsNotNone(triangle)
        store = (
            "   vstore3(ctx->index_bias + (uint3)(index0, index1, index2), 0,\n"
            "           (global uint *)ctx->Index + indexStorageBaseOffset);"
        )
        self.assertIn(store, triangle.group())
        triangle = triangle.group().replace(store, r"""
   uint32_t *out = ctx->Index + indexStorageBaseOffset;
   out[0] = ctx->index_bias + index0;
   out[1] = ctx->index_bias + index1;
   out[2] = ctx->index_bias + index2;""")
        start = draw.index("   t->p = (struct poly_tess_params){")
        end = draw.index("\n   };", start)
        ccw = re.search(r"\.ccw\s*=\s*(.*?),", draw[start:end], re.DOTALL)
        self.assertIsNotNone(ccw)
        assignments = []
        for domain in ("tri", "quad"):
            start = helper.index(f"poly_tess_{domain}_process(")
            ctx = re.search(
                r"struct CHWTessellator ctx = \{(.*?)\};",
                helper[start:], re.DOTALL,
            )
            self.assertIsNotNone(ctx)
            assignment = re.search(r"\.swap_winding\s*=\s*(.*?),", ctx.group(1))
            self.assertIsNotNone(assignment)
            assignments.append(assignment.group(1))
        fallback_start = draw.index("} else {\n         panlib_tessellate(&ctx")
        fallback_end = draw.index("\n      }", fallback_start)
        fallback = draw[fallback_start:fallback_end]
        self.assertRegex(fallback, r"panlib_tess_gen\s*\(")
        self.assertNotRegex(
            fallback, r"panlib_tessellate\([^;]*POLY_TESS_MODE_WITH_COUNTS",
        )
        option = re.search(
            r"device->tess_opt\.winding_inline\s*=\s*(.*?);",
            device, re.DOTALL,
        )
        self.assertIsNotNone(option)
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define private
#define POLY_TESS_CCW_INLINE 2u
struct CHWTessellator { bool swap_winding; uint32_t index_bias, *Index; };
static int PatchIndexValue(struct CHWTessellator *ctx, int value)
{ (void)ctx; return value + 100; }
""" + triangle + r"""
struct panvk_device { struct { bool winding_inline; } tess_opt; };
struct poly_tess_params { uint32_t ccw; };
static bool tri_swap(const struct poly_tess_params *p)
{ return """ + assignments[0] + r"""; }
static bool quad_swap(const struct poly_tess_params *p)
{ return """ + assignments[1] + r"""; }
static int option_value = -1;
static int debug_get_num_option(const char *name, int fallback)
{
   assert(!strcmp(name, "PANVK_TESS_WINDING_INLINE"));
   return option_value < 0 ? fallback : option_value;
}
static void initialize_option(struct panvk_device *device)
{
   device->tess_opt.winding_inline = """ + option.group(1) + r""";
}
static uint32_t choose_winding(struct panvk_device *dev, bool ccw)
{
   (void)dev;
   return """ + ccw.group(1) + r""";
}
int main(void)
{
   uint32_t indices[6] = {0};
   struct CHWTessellator ctx = { .index_bias = 20, .Index = indices };
   DefineTriangle(&ctx, 1, 3, 7, 0);
   assert(indices[0] == 121 && indices[1] == 123 && indices[2] == 127);
   ctx.swap_winding = true;
   DefineTriangle(&ctx, 1, 3, 7, 3);
   assert(indices[3] == 121 && indices[4] == 127 && indices[5] == 123);
   for (uint32_t winding = 0; winding <= 2; winding++) {
      struct poly_tess_params p = { .ccw = winding };
      assert(tri_swap(&p) == (winding == 2));
      assert(quad_swap(&p) == (winding == 2));
   }
   struct panvk_device dev = {0};
   initialize_option(&dev);
   assert(dev.tess_opt.winding_inline);
   option_value = 0;
   initialize_option(&dev);
   assert(choose_winding(&dev, false) == 0);
   assert(choose_winding(&dev, true) == 1);
   option_value = 1;
   initialize_option(&dev);
   assert(choose_winding(&dev, false) == 0);
   assert(choose_winding(&dev, true) == POLY_TESS_CCW_INLINE);
   return 0;
}
""")

    def test_bc23_palette_transcode_keeps_alpha_and_fallback(self):
        shader = (MESA / "src/panfrost/vulkan/bc/panvk_bc_etc2.comp").read_text()
        run_c(r"""
#include <assert.h>
#include "c_subset.h"
""" + shader.split("\n", 1)[1] + r"""
#include "panvk_bc_eac_lut.h"
static uint32_t random_word(uint32_t *state)
{
   *state = *state * 1664525u + 1013904223u;
   return *state;
}
int main(void)
{
   const uint bc23_pal = 0x2000000u;
   static uint32_t lut[PANVK_BC_EAC_KINDS][2 * PANVK_BC_EAC_KEYS];
   for (int kind = 0; kind < PANVK_BC_EAC_KINDS; kind++)
      panvk_bc_eac_expand(kind, lut[kind]);
   uint32_t state = 0x12345678, changed = 0;
   for (unsigned i = 0; i < 256; i++) {
      uint opts = 0x1020000u | (i & 1 ? OPT_EAC_SEARCH : 0);
      uint w[4];
      for (unsigned j = 0; j < 4; j++)
         w[j] = random_word(&state);
      for (uint mode = XC_BC2; mode <= XC_BC3; mode++) {
         xc_eac_lut = lut[0];
         transcode_block(mode, w[0], w[1], w[2], w[3], opts);
         uint old[4] = {g_out0, g_out1, g_out2, g_out3};
         bc_decode_color(w[2], w[3], true);
         etc2_encode_rgb(false, opts);
         assert(old[2] == g_w0 && old[3] == g_w1);
         transcode_block(mode, w[0], w[1], w[2], w[3], opts | bc23_pal);
         assert(g_out0 == old[0] && g_out1 == old[1]);
         changed += g_out2 != old[2] || g_out3 != old[3];
         uint actual0 = g_out2, actual1 = g_out3;
         bc_decode_color(w[2], w[3], true);
         etc2_encode_bc1_pal(false, opts | bc23_pal);
         assert(actual0 == g_w0 && actual1 == g_w1);
      }
      const uint unaffected[] = {XC_BC1_RGB, XC_BC1_RGBA, XC_BC4_U,
                                 XC_BC4_S, XC_BC5_U, XC_BC5_S};
      for (unsigned j = 0; j < sizeof(unaffected) / sizeof(unaffected[0]); j++) {
         xc_eac_lut = lut[unaffected[j] == XC_BC4_S ||
                          unaffected[j] == XC_BC5_S ? 2 : 1];
         transcode_block(unaffected[j], w[0], w[1], w[2], w[3], opts);
         uint old[4] = {g_out0, g_out1, g_out2, g_out3};
         transcode_block(unaffected[j], w[0], w[1], w[2], w[3],
                         opts | bc23_pal);
         assert(g_out0 == old[0] && g_out1 == old[1] &&
                g_out2 == old[2] && g_out3 == old[3]);
      }
   }
   assert(changed > 0);
   return 0;
}
""", cc_args=(f"-I{ROOT / 'tests/bc-host'}",
              f"-I{MESA / 'src/panfrost/vulkan/bc'}",
              "-Wno-unused-function", "-Wno-unused-variable", "-lm"))

    def test_bc23_palette_option_defaults_and_override(self):
        source = (MESA / "src/panfrost/vulkan/panvk_physical_device.c").read_text()
        match = re.search(
            r"uint32_t\npanvk_bc_lm_opts\(void\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        run_c(r"""
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>
static const char *os_get_option(const char *name) { return getenv(name); }
""" + match.group() + r"""
static void check(const char *value, uint32_t expected)
{
   pid_t child = fork();
   assert(child >= 0);
   if (!child) {
      if (value) setenv("PANVK_BC_LM_OPTS", value, 1);
      else unsetenv("PANVK_BC_LM_OPTS");
      _exit(panvk_bc_lm_opts() == expected ? 0 : 1);
   }
   int status;
   assert(waitpid(child, &status, 0) == child);
   assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
}
int main(void)
{
   check(NULL, 0x3020000u);
   check("0x1020000", 0x1020000u);
   check("0", 0);
   return 0;
}
""")

    def test_pool_flush_covers_used_transient_and_all_other_buffers(self):
        source = (MESA / "src/panfrost/vulkan/panvk_mempool.c").read_text()
        start = source.index("void\npanvk_pool_flush_maps(")
        end = source.index("\n}", start) + 2
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>
#include "util/list.h"
#define PAN_KMOD_BO_FLAG_WB_MMAP 1
#define p_atomic_read(p) __atomic_load_n(p, __ATOMIC_ACQUIRE)
#define p_atomic_set(p, v) __atomic_store_n(p, v, __ATOMIC_RELEASE)
#define MIN2(a, b) ((a) < (b) ? (a) : (b))
#define ALIGN_POT(v, a) (((v) + (a) - 1) & ~((__typeof__(v))((a) - 1)))
struct bo { size_t size; };
struct panvk_priv_bo { struct list_head node; struct bo *bo; unsigned id; };
struct panvk_pool {
   struct { unsigned create_flags; } props;
   struct list_head bos, big_bos;
   struct panvk_priv_bo *transient_bo;
   size_t transient_offset;
};
static size_t sizes[3];
static unsigned calls;
__attribute__((unused)) static const char *
os_get_option(const char *name) { return getenv(name); }
static void panvk_priv_bo_flush(struct panvk_priv_bo *bo,
                                size_t offset, size_t size)
{
   assert(offset == 0 && bo->id < 3 && !sizes[bo->id]);
   sizes[bo->id] = size;
   calls++;
}
""" + source[start:end] + r"""
static void reset_calls(void) { calls = 0; sizes[0] = sizes[1] = sizes[2] = 0; }
static void check(bool full)
{
   assert(!setenv("PANVK_POOL_FLUSH_FULL", full ? "1" : "0", 1));
   struct panvk_pool pool = {.props.create_flags = PAN_KMOD_BO_FLAG_WB_MMAP};
   struct bo memory[3] = {{256}, {512}, {1024}};
   struct panvk_priv_bo bufs[3] = {
      {.bo = &memory[0], .id = 0}, {.bo = &memory[1], .id = 1},
      {.bo = &memory[2], .id = 2},
   };
   list_inithead(&pool.bos); list_inithead(&pool.big_bos);
   list_addtail(&bufs[0].node, &pool.bos);
   list_addtail(&bufs[1].node, &pool.bos);
   list_addtail(&bufs[2].node, &pool.big_bos);
   pool.transient_bo = &bufs[0]; pool.transient_offset = 1;
   panvk_pool_flush_maps(&pool);
   assert(calls == 3 && sizes[0] == (full ? 256 : 64));
   assert(sizes[1] == 512 && sizes[2] == 1024);
   reset_calls(); pool.transient_offset = 65;
   panvk_pool_flush_maps(&pool);
   assert(calls == 3 && sizes[0] == (full ? 256 : 128));
   reset_calls(); pool.transient_bo = &bufs[2];
   panvk_pool_flush_maps(&pool);
   assert(calls == 3 && sizes[0] == 256 && sizes[1] == 512);
   assert(sizes[2] == (full ? 1024 : 128));
   reset_calls(); pool.transient_offset = 0;
   panvk_pool_flush_maps(&pool);
   assert(calls == (full ? 3 : 2) && sizes[2] == (full ? 1024 : 0));
   reset_calls(); pool.transient_offset = 4096;
   panvk_pool_flush_maps(&pool);
   assert(calls == 3 && sizes[2] == 1024);
   reset_calls(); pool.transient_bo = NULL;
   panvk_pool_flush_maps(&pool);
   assert(calls == 3 && sizes[0] == 256 && sizes[2] == 1024);
   reset_calls(); pool.props.create_flags = 0;
   panvk_pool_flush_maps(&pool);
   assert(!calls);
}
int main(void)
{
   for (unsigned full = 0; full < 2; full++) {
      pid_t child = fork();
      assert(child >= 0);
      if (!child) { check(full); _exit(0); }
      int status;
      assert(waitpid(child, &status, 0) == child);
      assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
   }
   return 0;
}
""", cc_args=("-I" + str(MESA / "src"),))

    def test_pool_flush_configuration_threadsafe(self):
        source = (MESA / "src/panfrost/vulkan/panvk_mempool.c").read_text()
        start = source.index("void\npanvk_pool_flush_maps(")
        end = source.index("\n}", start) + 2
        flags = ("-pthread", "-I" + str(MESA / "src"))
        if os.environ.get("PANVK_TEST_TSAN") == "1":
            flags += ("-fsanitize=thread",)
        run_c(r"""
#include <assert.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdlib.h>
#include "util/list.h"
#define THREADS 8
#define PAN_KMOD_BO_FLAG_WB_MMAP 1
#define p_atomic_read(p) __atomic_load_n(p, __ATOMIC_ACQUIRE)
#define p_atomic_set(p, v) __atomic_store_n(p, v, __ATOMIC_RELEASE)
#define MIN2(a, b) ((a) < (b) ? (a) : (b))
#define ALIGN_POT(v, a) (((v) + (a) - 1) & ~((__typeof__(v))((a) - 1)))
struct bo { size_t size; };
struct panvk_priv_bo { struct list_head node; struct bo *bo; };
struct panvk_pool {
   struct { unsigned create_flags; } props;
   struct list_head bos, big_bos;
   struct panvk_priv_bo *transient_bo;
   size_t transient_offset;
};
static int entrants;
static const char *read_option(const char *name)
{
   (void)name;
   __atomic_add_fetch(&entrants, 1, __ATOMIC_SEQ_CST);
   while (__atomic_load_n(&entrants, __ATOMIC_SEQ_CST) != THREADS)
      sched_yield();
   return "0";
}
#define getenv(name) read_option(name)
#define os_get_option(name) read_option(name)
static void panvk_priv_bo_flush(struct panvk_priv_bo *bo,
                                size_t offset, size_t size)
{
   (void)bo; (void)offset; (void)size;
   abort();
}
""" + source[start:end] + r"""
static void *flush(void *arg)
{
   (void)arg;
   struct panvk_pool pool = {.props.create_flags = PAN_KMOD_BO_FLAG_WB_MMAP};
   list_inithead(&pool.bos); list_inithead(&pool.big_bos);
   panvk_pool_flush_maps(&pool);
   return NULL;
}
int main(void)
{
   pthread_t threads[THREADS];
   for (int i = 0; i < THREADS; i++)
      assert(!pthread_create(&threads[i], NULL, flush, NULL));
   for (int i = 0; i < THREADS; i++)
      assert(!pthread_join(threads[i], NULL));
   return 0;
}
""", cc_args=flags)

    def test_command_pool_releases_only_free_resources_after_reset_or_trim(self):
        source = (MESA / "src/panfrost/vulkan/panvk_cmd_pool.c").read_text()
        start = source.find("static bool\npanvk_cmd_pool_trim_enabled(void)")
        if start < 0:
            start = source.index("VKAPI_ATTR VkResult VKAPI_CALL\npanvk_ResetCommandPool(")
            end = source.index("\n}", start) + 2
            implementation = source[start:end] + (
                "\n#define panvk_TrimCommandPool vk_common_TrimCommandPool\n"
            )
        else:
            end = source.index("\n}", source.index("panvk_TrimCommandPool(", start)) + 2
            implementation = source[start:end]
            auto = source.find("static bool\npanvk_cmd_pool_autotrim_enabled(", start, end)
            if auto >= 0:
                reset = source.index("VKAPI_ATTR VkResult VKAPI_CALL\npanvk_ResetCommandPool(", auto)
                implementation = source[start:auto] + r"""
struct panvk_device;
static bool panvk_cmd_pool_autotrim_enabled(struct panvk_device *dev)
{ (void)dev; return false; }
__attribute__((unused)) static unsigned panvk_cmd_pool_autotrim_window(void)
{ return 0; }
#define PANVK_CMD_POOL_BO_POOLS 5
static void panvk_cmd_pool_bo_pools(struct panvk_cmd_pool *pool,
                                    struct panvk_bo_pool *out[5])
{
   out[0] = &pool->cs_bo_pool; out[1] = &pool->desc_bo_pool;
   out[2] = &pool->varying_bo_pool; out[3] = &pool->tls_bo_pool;
   out[4] = &pool->tls_big_bo_pool;
}
static void panvk_bo_pool_trim_to(struct panvk_bo_pool *pool, unsigned have,
                                  unsigned keep)
{ (void)pool; (void)have; (void)keep; }
""" + source[reset:end]
        run_c(r"""
#include <assert.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>
#include "util/list.h"
#define VKAPI_ATTR
#define VKAPI_CALL
#define VK_SUCCESS 0
#define VK_COMMAND_POOL_RESET_RELEASE_RESOURCES_BIT 1
#define VK_FROM_HANDLE(type, name, handle) struct type *name = (handle)
#define p_atomic_read(p) __atomic_load_n(p, __ATOMIC_ACQUIRE)
#define p_atomic_set(p, v) __atomic_store_n(p, v, __ATOMIC_RELEASE)
#define MAX2(a, b) ((a) > (b) ? (a) : (b))
typedef int VkResult;
typedef void *VkDevice;
typedef uint32_t VkCommandPoolResetFlags, VkCommandPoolTrimFlags;
struct panvk_cmd_pool_obj { struct list_head node; };
struct panvk_bo_pool { unsigned free_count, freed; struct list_head free_bos; };
struct panvk_cmd_pool {
   struct { int alloc; } vk;
   struct panvk_bo_pool cs_bo_pool, desc_bo_pool, varying_bo_pool;
   struct panvk_bo_pool tls_bo_pool, tls_big_bo_pool;
   struct list_head push_sets, active_sets;
   struct { unsigned cur[5], prev[5], resets; } autotrim;
};
typedef struct panvk_cmd_pool *VkCommandPool;
static unsigned freed_sets, reset_calls, trim_calls;
static bool fail_reset;
__attribute__((unused)) static const char *
os_get_option(const char *name) { return getenv(name); }
static void panvk_bo_pool_cleanup(struct panvk_bo_pool *pool)
{
   pool->freed += pool->free_count;
   pool->free_count = 0;
}
__attribute__((unused)) static void vk_free(void *alloc, void *object)
{
   (void)alloc;
   freed_sets++;
   free(object);
}
static void add_free_push_set(struct panvk_cmd_pool *pool)
{
   struct panvk_cmd_pool_obj *obj = malloc(sizeof(*obj));
   assert(obj);
   list_addtail(&obj->node, &pool->push_sets);
}
static void return_resources(struct panvk_cmd_pool *pool, unsigned count)
{
   pool->cs_bo_pool.free_count += count;
   pool->desc_bo_pool.free_count += count;
   pool->varying_bo_pool.free_count += count;
   pool->tls_bo_pool.free_count += count;
   pool->tls_big_bo_pool.free_count += count;
   add_free_push_set(pool);
}
static VkResult vk_common_ResetCommandPool(VkDevice device, VkCommandPool pool,
                                           VkCommandPoolResetFlags flags)
{
   (void)device; (void)flags;
   reset_calls++;
   return_resources(pool, 10);
   return fail_reset ? -7 : VK_SUCCESS;
}
static void vk_common_TrimCommandPool(VkDevice device, VkCommandPool pool,
                                      VkCommandPoolTrimFlags flags)
{
   (void)device; (void)flags;
   trim_calls++;
   return_resources(pool, 20);
}
""" + implementation + r"""
static void check(bool enabled)
{
   assert(!setenv("PANVK_CMD_POOL_TRIM", enabled ? "1" : "0", 1));
   struct panvk_cmd_pool pool = {0};
   struct panvk_cmd_pool_obj active;
   list_inithead(&pool.push_sets);
   list_inithead(&pool.active_sets);
   list_addtail(&active.node, &pool.active_sets);
   return_resources(&pool, 1);
   assert(panvk_ResetCommandPool(NULL, &pool, 0) == VK_SUCCESS);
   assert(pool.cs_bo_pool.free_count == 11 && !pool.cs_bo_pool.freed);
   pool.autotrim.cur[0] = 12;
   pool.autotrim.prev[0] = 8;
   pool.autotrim.resets = 3;
   assert(panvk_ResetCommandPool(NULL, &pool,
                                VK_COMMAND_POOL_RESET_RELEASE_RESOURCES_BIT) ==
          VK_SUCCESS);
   if (enabled) {
      assert(!pool.autotrim.cur[0] && !pool.autotrim.prev[0] &&
             !pool.autotrim.resets);
      assert(pool.cs_bo_pool.freed == 21 && !pool.cs_bo_pool.free_count);
      assert(pool.desc_bo_pool.freed == 21 && pool.varying_bo_pool.freed == 21);
      assert(pool.tls_bo_pool.freed == 21 && pool.tls_big_bo_pool.freed == 21);
      assert(freed_sets == 3 && list_is_empty(&pool.push_sets));
   } else {
      assert(!pool.cs_bo_pool.freed && pool.cs_bo_pool.free_count == 21);
      assert(pool.tls_big_bo_pool.freed == 11 &&
             pool.tls_big_bo_pool.free_count == 10);
      assert(!freed_sets);
      assert(pool.autotrim.cur[0] == 12 && pool.autotrim.resets == 3);
   }
   pool.autotrim.cur[0] = 5;
   fail_reset = true;
   assert(panvk_ResetCommandPool(NULL, &pool,
                                VK_COMMAND_POOL_RESET_RELEASE_RESOURCES_BIT) == -7);
   assert(pool.autotrim.cur[0] == 5);
   if (enabled)
      assert(pool.cs_bo_pool.freed == 21 && pool.cs_bo_pool.free_count == 10);
   panvk_TrimCommandPool(NULL, &pool, 0);
   assert(reset_calls == 3 && trim_calls == 1);
   assert(!list_is_empty(&pool.active_sets) && active.node.next == &pool.active_sets);
   if (enabled) {
      assert(!pool.autotrim.cur[0]);
      assert(pool.cs_bo_pool.freed == 51 && !pool.cs_bo_pool.free_count);
      assert(freed_sets == 5 && list_is_empty(&pool.push_sets));
   } else {
      assert(pool.autotrim.cur[0] == 5);
      assert(!pool.cs_bo_pool.freed && pool.cs_bo_pool.free_count == 51);
   }
}
int main(void)
{
   for (unsigned enabled = 0; enabled < 2; enabled++) {
      pid_t child = fork();
      assert(child >= 0);
      if (!child) { check(enabled); _exit(0); }
      int status;
      assert(waitpid(child, &status, 0) == child);
      assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
   }
   return 0;
}
""", cc_args=("-I" + str(MESA / "src"),))

    def test_command_pool_trim_configuration_threadsafe(self):
        source = (MESA / "src/panfrost/vulkan/panvk_cmd_pool.c").read_text()
        match = re.search(
            r"static bool\npanvk_cmd_pool_trim_enabled\(void\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        flags = ("-pthread",)
        if os.environ.get("PANVK_TEST_TSAN") == "1":
            flags += ("-fsanitize=thread",)
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <pthread.h>
#include <sched.h>
#include <stdlib.h>
#define THREADS 8
#define p_atomic_read(p) __atomic_load_n(p, __ATOMIC_ACQUIRE)
#define p_atomic_set(p, v) __atomic_store_n(p, v, __ATOMIC_RELEASE)
static int entrants;
static const char *read_option(const char *name)
{
   (void)name;
   __atomic_add_fetch(&entrants, 1, __ATOMIC_SEQ_CST);
   while (__atomic_load_n(&entrants, __ATOMIC_SEQ_CST) != THREADS)
      sched_yield();
   return "1";
}
#define getenv(name) read_option(name)
#define os_get_option(name) read_option(name)
""" + match.group() + r"""
static void *read_trim_option(void *arg)
{
   (void)arg;
   assert(panvk_cmd_pool_trim_enabled());
   return NULL;
}
int main(void)
{
   pthread_t threads[THREADS];
   for (int i = 0; i < THREADS; i++)
      assert(!pthread_create(&threads[i], NULL, read_trim_option, NULL));
   for (int i = 0; i < THREADS; i++)
      assert(!pthread_join(threads[i], NULL));
   return 0;
}
""", cc_args=flags)

    def test_command_pool_autotrim_preserves_live_references(self):
        source = (MESA / "src/panfrost/vulkan/panvk_cmd_pool.c").read_text()
        start = source.index("static bool\npanvk_cmd_pool_autotrim_enabled(")
        trim = source.index("static void\npanvk_bo_pool_trim_to(", start)
        end = source.index("\n}", trim) + 2
        reset = source.index("VKAPI_ATTR VkResult VKAPI_CALL\npanvk_ResetCommandPool(", end)
        reset_end = source.index("\n}", reset) + 2
        implementation = source[start:end] + "\n" + source[reset:reset_end]
        run_c(r"""
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>
#include "util/list.h"
#define VKAPI_ATTR
#define VKAPI_CALL
#define VK_SUCCESS 0
#define VK_COMMAND_POOL_RESET_RELEASE_RESOURCES_BIT 1
#define VK_FROM_HANDLE(type, name, handle) struct type *name = (handle)
#define MAX2(a, b) ((a) > (b) ? (a) : (b))
#define MIN2(a, b) ((a) < (b) ? (a) : (b))
#define p_atomic_read(p) __atomic_load_n(p, __ATOMIC_ACQUIRE)
#define p_atomic_set(p, v) __atomic_store_n(p, v, __ATOMIC_RELEASE)
#define p_atomic_inc(p) __atomic_add_fetch(p, 1, __ATOMIC_SEQ_CST)
#define p_atomic_add(p, v) __atomic_add_fetch(p, v, __ATOMIC_SEQ_CST)
#define to_panvk_physical_device(p) (p)
#define pan_arch(id) (id)
#define pan_kmod_bo_size(bo) ((bo)->size)
#define os_get_option(name) getenv(name)
#define mesa_logw(...) (++warnings)
typedef int VkResult;
typedef uint32_t VkCommandPoolResetFlags;
struct fake_kmod_dev { struct { int gpu_id; } props; };
struct panvk_physical_device { struct { struct fake_kmod_dev *dev; } kmod; };
struct panvk_device { struct { struct panvk_physical_device *physical; } vk; };
typedef struct panvk_device *VkDevice;
struct panvk_priv_bo {
   struct list_head node;
   unsigned refs;
   size_t size;
   struct panvk_priv_bo *bo;
   bool fresh;
};
static struct { unsigned cmdpool_trim_bos; size_t cmdpool_trim_B; } panvk_mem_stats;
struct panvk_bo_pool { struct list_head free_bos; };
struct panvk_cmd_pool {
   struct panvk_bo_pool cs_bo_pool, desc_bo_pool, varying_bo_pool;
   struct panvk_bo_pool tls_bo_pool, tls_big_bo_pool;
   struct { unsigned cur[5], prev[5], resets; } autotrim;
};
typedef struct panvk_cmd_pool *VkCommandPool;
static bool trim_enabled, fail_reset;
static unsigned unrefs, destroyed;
__attribute__((unused)) static unsigned warnings;
static unsigned returned_count = 4;
static struct panvk_priv_bo *external;
static bool panvk_cmd_pool_trim_enabled(void) { return trim_enabled; }
static bool debug_get_bool_option(const char *name, bool fallback)
{
   const char *value = getenv(name);
   return value ? value[0] != '0' : fallback;
}
static void panvk_priv_bo_unref(struct panvk_priv_bo *bo)
{
   assert(bo->refs);
   unrefs++;
   if (!--bo->refs) { destroyed++; free(bo); }
}
static void panvk_bo_pool_cleanup(struct panvk_bo_pool *pool)
{
   while (!list_is_empty(&pool->free_bos)) {
      struct panvk_priv_bo *bo =
         list_first_entry(&pool->free_bos, struct panvk_priv_bo, node);
      list_del(&bo->node);
      panvk_priv_bo_unref(bo);
   }
}
static void panvk_cmd_pool_release_free_bos(struct panvk_cmd_pool *pool)
{
   panvk_bo_pool_cleanup(&pool->cs_bo_pool);
   panvk_bo_pool_cleanup(&pool->desc_bo_pool);
   panvk_bo_pool_cleanup(&pool->varying_bo_pool);
   panvk_bo_pool_cleanup(&pool->tls_bo_pool);
   panvk_bo_pool_cleanup(&pool->tls_big_bo_pool);
   memset(&pool->autotrim, 0, sizeof(pool->autotrim));
}
static void add_bo(struct panvk_bo_pool *pool, bool shared, bool fresh)
{
   struct panvk_priv_bo *bo = malloc(sizeof(*bo));
   assert(bo);
   bo->refs = shared ? 2 : 1;
   bo->size = 4096;
   bo->bo = bo;
   bo->fresh = fresh;
   if (shared) external = bo;
   list_addtail(&bo->node, &pool->free_bos);
}
static VkResult vk_common_ResetCommandPool(VkDevice device, VkCommandPool pool,
                                           VkCommandPoolResetFlags flags)
{
   (void)device; (void)flags;
   struct panvk_bo_pool *pools[] = {
      &pool->cs_bo_pool, &pool->desc_bo_pool, &pool->varying_bo_pool,
      &pool->tls_bo_pool, &pool->tls_big_bo_pool,
   };
   for (unsigned i = 0; i < 5; i++)
      for (unsigned j = 0; j < returned_count; j++)
         add_bo(pools[i], false, true);
   return fail_reset ? -7 : VK_SUCCESS;
}
""" + implementation + r"""
static void check(unsigned which)
{
   trim_enabled = which != 1;
   fail_reset = which == 4;
   assert(!setenv("PANVK_CMD_POOL_AUTOTRIM", which == 5 ? "0" : "1", 1));
   assert(!setenv("PANVK_CMD_POOL_AUTOTRIM_WINDOW", which == 6 ? "2" : "0", 1));
   struct fake_kmod_dev kmod = { .props.gpu_id = which == 2 ? 9 : 11 };
   struct panvk_physical_device pdev = { .kmod.dev = &kmod };
   struct panvk_device dev = { .vk.physical = &pdev };
   struct panvk_cmd_pool pool = {0};
   struct panvk_bo_pool *pools[] = {
      &pool.cs_bo_pool, &pool.desc_bo_pool, &pool.varying_bo_pool,
      &pool.tls_bo_pool, &pool.tls_big_bo_pool,
   };
   for (unsigned i = 0; i < 5; i++) {
      list_inithead(&pools[i]->free_bos);
      for (unsigned j = 0; j < 20; j++)
         add_bo(pools[i], i == 0 && j == 0, false);
   }
   if (which == 6) {
      const unsigned expected[] = {15, 15, 15, 15, 3};
      for (unsigned step = 0; step < 5; step++) {
         returned_count = step ? 1 : 12;
         assert(panvk_ResetCommandPool(&dev, &pool, 0) == VK_SUCCESS);
         for (unsigned i = 0; i < 5; i++)
            assert(list_length(&pools[i]->free_bos) == expected[step]);
      }
      return;
   }
   unsigned flags = which == 3 ? VK_COMMAND_POOL_RESET_RELEASE_RESOURCES_BIT : 0;
   assert(panvk_ResetCommandPool(&dev, &pool, flags) ==
          (fail_reset ? -7 : VK_SUCCESS));
   unsigned expected = which == 0 ? 6 : which == 3 ? 0 : 24;
   for (unsigned i = 0; i < 5; i++) {
      assert(list_length(&pools[i]->free_bos) == expected);
      unsigned fresh = 0;
      list_for_each_entry(struct panvk_priv_bo, bo, &pools[i]->free_bos, node)
         fresh += bo->fresh;
      assert(fresh == (which == 3 ? 0 : 4));
   }
   assert(unrefs == (24 - expected) * 5);
   assert(panvk_mem_stats.cmdpool_trim_bos == (which == 0 ? 90 : 0));
   assert(panvk_mem_stats.cmdpool_trim_B == (which == 0 ? 90 * 4096 : 0));
   if (which == 0 || which == 3) {
      assert(external->refs == 1 && destroyed == unrefs - 1);
      panvk_priv_bo_unref(external);
   } else {
      assert(external->refs == 2 && destroyed == 0);
   }
}
int main(void)
{
   for (unsigned i = 0; i < 7; i++) {
      pid_t child = fork();
      assert(child >= 0);
      if (!child) { check(i); _exit(0); }
      int status;
      assert(waitpid(child, &status, 0) == child);
      assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
   }
   return 0;
}
""", cc_args=("-I" + str(MESA / "src"),))

    def test_command_pool_autotrim_configuration_threadsafe(self):
        source = (MESA / "src/panfrost/vulkan/panvk_cmd_pool.c").read_text()
        match = re.search(
            r"static bool\npanvk_cmd_pool_autotrim_enabled\(.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        flags = ("-pthread",)
        if os.environ.get("PANVK_TEST_TSAN") == "1":
            flags += ("-fsanitize=thread",)
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <pthread.h>
#include <sched.h>
#define THREADS 8
#define p_atomic_read(p) __atomic_load_n(p, __ATOMIC_ACQUIRE)
#define p_atomic_set(p, v) __atomic_store_n(p, v, __ATOMIC_RELEASE)
#define to_panvk_physical_device(p) (p)
#define pan_arch(id) (id)
struct fake_kmod_dev { struct { int gpu_id; } props; };
struct panvk_physical_device { struct { struct fake_kmod_dev *dev; } kmod; };
struct panvk_device { struct { struct panvk_physical_device *physical; } vk; };
static int entrants;
static bool debug_get_bool_option(const char *name, bool fallback)
{
   (void)name; (void)fallback;
   __atomic_add_fetch(&entrants, 1, __ATOMIC_SEQ_CST);
   while (__atomic_load_n(&entrants, __ATOMIC_SEQ_CST) != THREADS)
      sched_yield();
   return true;
}
""" + match.group() + r"""
static void *read_option(void *arg)
{
   assert(panvk_cmd_pool_autotrim_enabled(arg));
   return NULL;
}
int main(void)
{
   struct fake_kmod_dev kmod = { .props.gpu_id = 11 };
   struct panvk_physical_device pdev = { .kmod.dev = &kmod };
   struct panvk_device dev = { .vk.physical = &pdev };
   pthread_t threads[THREADS];
   for (int i = 0; i < THREADS; i++)
      assert(!pthread_create(&threads[i], NULL, read_option, &dev));
   for (int i = 0; i < THREADS; i++)
      assert(!pthread_join(threads[i], NULL));
   return 0;
}
""", cc_args=flags)

    def test_command_pool_autotrim_window_options_and_threads(self):
        source = (MESA / "src/panfrost/vulkan/panvk_cmd_pool.c").read_text()
        match = re.search(
            r"static unsigned\npanvk_cmd_pool_autotrim_window\(void\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        flags = ("-pthread",)
        if os.environ.get("PANVK_TEST_TSAN") == "1":
            flags += ("-fsanitize=thread",)
        run_c(r"""
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>
#define p_atomic_read(p) __atomic_load_n(p, __ATOMIC_ACQUIRE)
#define p_atomic_set(p, v) __atomic_store_n(p, v, __ATOMIC_RELEASE)
#define os_get_option(name) getenv(name)
#define mesa_logw(...) (++warnings)
static unsigned warnings;
""" + match.group() + r"""
static void *read_option(void *unused)
{
   (void)unused;
   for (unsigned i = 0; i < 10000; i++)
      assert(panvk_cmd_pool_autotrim_window() == 2);
   return NULL;
}
int main(void)
{
   const char *options[] = {
      NULL, "0", "0x10", "junk", "-1", "4294967296",
      "18446744073709551616",
   };
   const unsigned expected[] = {64, 0, 16, 64, 64, UINT_MAX, 64};
   for (unsigned i = 0; i < sizeof(options) / sizeof(options[0]); i++) {
      pid_t child = fork();
      assert(child >= 0);
      if (!child) {
         if (options[i])
            assert(!setenv("PANVK_CMD_POOL_AUTOTRIM_WINDOW", options[i], 1));
         else
            assert(!unsetenv("PANVK_CMD_POOL_AUTOTRIM_WINDOW"));
         assert(panvk_cmd_pool_autotrim_window() == expected[i]);
         assert(warnings == (i >= 3));
         _exit(0);
      }
      int status;
      assert(waitpid(child, &status, 0) == child);
      assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
   }
   assert(!setenv("PANVK_CMD_POOL_AUTOTRIM_WINDOW", "2", 1));
   pthread_t threads[16];
   for (unsigned i = 0; i < 16; i++)
      assert(!pthread_create(&threads[i], NULL, read_option, NULL));
   for (unsigned i = 0; i < 16; i++)
      assert(!pthread_join(threads[i], NULL));
   return 0;
}
""", cc_args=flags)

    def test_device_tls_references_and_allocation_failures(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_buffer.c").read_text()
        start = source.index("static bool\ndev_tls_free_old(void)")
        end = source.index("\nstatic void\nemit_tls(", start)
        implementation = source[start:end]
        run_c(r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>
#define VK_SUCCESS 0
#define VK_ERROR_OUT_OF_HOST_MEMORY -1
#define VK_ERROR_OUT_OF_DEVICE_MEMORY -2
#define VK_SYSTEM_ALLOCATION_SCOPE_DEVICE 1
#define PAN_KMOD_BO_FLAG_NO_MMAP 1
#define PANVK_MEM_DEV_TLS 1
#define p_atomic_read(p) __atomic_load_n(p, __ATOMIC_ACQUIRE)
#define p_atomic_set(p, v) __atomic_store_n(p, v, __ATOMIC_RELEASE)
#define p_atomic_add(p, v) __atomic_add_fetch(p, v, __ATOMIC_SEQ_CST)
#define to_panvk_device(p) (p)
#define os_get_option(name) getenv(name)
#define mesa_logw(...) (++warnings)
#define panvk_device_adjust_bo_flags(dev, flags) (flags)
#define pan_kmod_bo_size(bo) ((bo)->size)
#define simple_mtx_lock(lock) ((void)(lock))
#define simple_mtx_unlock(lock) ((void)(lock))
typedef int VkResult;
struct util_dynarray { void *data[32]; unsigned count; bool fail; };
static void *grow(struct util_dynarray *array, unsigned size, unsigned count)
{
   assert(size == sizeof(void *) && count == 1);
   if (array->fail) { array->fail = false; return NULL; }
   assert(array->count < 32);
   return &array->data[array->count++];
}
#define util_dynarray_grow(a, type, n) ((type *)grow((a), sizeof(type), (n)))
#define util_dynarray_append(a, v) do { \
   __typeof__(v) tmp = (v); \
   void *slot = grow((a), sizeof(tmp), 1); \
   assert(slot); \
   memcpy(slot, &tmp, sizeof(tmp)); \
} while (0)
#define util_dynarray_clear(a) ((a)->count = 0)
#define util_dynarray_num_elements(a, type) ((a)->count)
#define util_dynarray_top(a, type) (((type *)(a)->data)[(a)->count - 1])
#define util_dynarray_foreach(a, type, it) \
   for (type *it = (type *)(a)->data; it < (type *)(a)->data + (a)->count; it++)
struct panvk_priv_bo {
   struct panvk_priv_bo *bo;
   uint64_t size;
   unsigned refs;
   struct { uint64_t dev; } addr;
};
struct panvk_device {
   struct { int lock; struct util_dynarray bos; uint64_t last_big_ns; } tls;
};
struct panvk_cmd_buffer {
   struct { struct { struct panvk_device *device; } base; VkResult error; } vk;
   struct util_dynarray dev_tls_refs;
};
static struct panvk_priv_bo objects[16];
static unsigned allocated, destroyed;
static unsigned warnings;
static uint64_t fake_now;
static VkResult create_error;
static bool free_old;
static struct { uint64_t dev_tls_freed_B, dev_tls_retired_B; } panvk_mem_stats;
static bool debug_get_bool_option(const char *name, bool fallback)
{ (void)name; (void)fallback; return free_old; }
__attribute__((unused)) static uint64_t os_time_get_nano(void) { return fake_now; }
static VkResult panvk_priv_bo_create_kind(
   struct panvk_device *dev, uint64_t size, unsigned flags, int scope,
   const char *label, struct panvk_priv_bo **out, int kind)
{
   (void)dev; (void)flags; (void)scope; (void)label; (void)kind;
   if (create_error) return create_error;
   assert(allocated < 16);
   struct panvk_priv_bo *bo = &objects[allocated++];
   *bo = (struct panvk_priv_bo){
      .bo = bo, .size = size, .refs = 1, .addr.dev = allocated * 4096,
   };
   *out = bo;
   return VK_SUCCESS;
}
static struct panvk_priv_bo *panvk_priv_bo_ref(struct panvk_priv_bo *bo)
{ assert(bo->refs); bo->refs++; return bo; }
static void panvk_priv_bo_unref(struct panvk_priv_bo *bo)
{ assert(bo->refs); if (!--bo->refs) destroyed++; }
#define vk_command_buffer_set_error(vk, err) ((vk)->error = (err))
""" + implementation + r"""
static void check(unsigned which)
{
   free_old = which != 1 && which != 12;
   struct panvk_device dev = {0};
   struct panvk_cmd_buffer a = { .vk.base.device = &dev };
   struct panvk_cmd_buffer b = { .vk.base.device = &dev };
   fake_now = UINT64_C(1000000000);
   if (which >= 5) {
      const char *option = which == 6 ? "0" :
                           which == 9 ? "junk" :
                           which == 10 ? "18446744073709551615" :
                           which == 11 ? "18446744073709551616" : "100";
      assert(!setenv("PANVK_TLS_SHRINK_MS", option, 1));
   }
   if (which == 5 || which == 6 || which == 8) {
      assert(get_device_tls(&a, 400));
      struct panvk_priv_bo *first = &objects[0];
      fake_now += UINT64_C(50000000);
      assert(get_device_tls(&b, 100) == first->addr.dev && allocated == 1);
      fake_now += UINT64_C(51000000);
      if (which == 8) create_error = VK_ERROR_OUT_OF_DEVICE_MEMORY;
      uint64_t addr = get_device_tls(&b, 100);
      if (which == 6) {
         assert(addr == first->addr.dev && allocated == 1);
      } else if (which == 8) {
         assert(addr == first->addr.dev && allocated == 1 && warnings == 1);
         assert(!b.vk.error);
         create_error = 0;
         fake_now += UINT64_C(50000000);
         assert(get_device_tls(&b, 100) == first->addr.dev && allocated == 1);
         fake_now += UINT64_C(51000000);
         assert(get_device_tls(&b, 100) == objects[1].addr.dev && allocated == 2);
      } else {
         assert(addr == objects[1].addr.dev && allocated == 2);
      }
      if (which != 6) {
         assert(first->refs == 2 && objects[1].refs == 2);
         dev_tls_release(&a);
         dev_tls_release(&b);
         assert(!first->refs && objects[1].refs == 1 && destroyed == 1);
      }
      return;
   }
   if (which == 7) {
      struct panvk_device other = {0};
      struct panvk_cmd_buffer c = { .vk.base.device = &other };
      assert(get_device_tls(&a, 400));
      assert(get_device_tls(&c, 400));
      fake_now += UINT64_C(101000000);
      assert(get_device_tls(&c, 400));
      assert(get_device_tls(&b, 100) == objects[2].addr.dev && allocated == 3);
      return;
   }
   if (which >= 9) {
      assert(get_device_tls(&a, 400));
      fake_now += UINT64_C(1000000000);
      assert(get_device_tls(&b, 100) == objects[0].addr.dev && allocated == 1);
      assert(warnings == (which == 12 ? 0 : 1));
      if (which == 9 || which == 11) {
         fake_now += UINT64_C(9001000000);
         assert(get_device_tls(&b, 100) == objects[1].addr.dev && allocated == 2);
      }
      return;
   }
   if (which == 2) {
      dev.tls.bos.fail = true;
      assert(!get_device_tls(&a, 64));
      assert(a.vk.error == VK_ERROR_OUT_OF_HOST_MEMORY);
      assert(allocated == 1 && destroyed == 1 && !dev.tls.bos.count);
      return;
   }
   if (which == 3) {
      create_error = VK_ERROR_OUT_OF_DEVICE_MEMORY;
      assert(!get_device_tls(&a, 64));
      assert(a.vk.error == VK_ERROR_OUT_OF_DEVICE_MEMORY);
      assert(!allocated && !dev.tls.bos.count);
      return;
   }
   assert(get_device_tls(&a, 64));
   struct panvk_priv_bo *first = &objects[0];
   if (which == 4) {
      b.dev_tls_refs.fail = true;
      assert(!get_device_tls(&b, 64));
      assert(b.vk.error == VK_ERROR_OUT_OF_HOST_MEMORY);
      assert(first->refs == 2 && !b.dev_tls_refs.count && !destroyed);
      return;
   }
   assert(get_device_tls(&a, 64));
   assert(get_device_tls(&b, 64));
   assert(get_device_tls(&b, 128));
   struct panvk_priv_bo *second = &objects[1];
   assert(allocated == 2 && !destroyed);
   if (!free_old) {
      assert(dev.tls.bos.count == 2 && !a.dev_tls_refs.count &&
             !b.dev_tls_refs.count && first->refs == 1 && second->refs == 1);
      return;
   }
   assert(dev.tls.bos.count == 1 && dev.tls.bos.data[0] == second);
   assert(a.dev_tls_refs.count == 1 && b.dev_tls_refs.count == 2);
   assert(first->refs == 2 && second->refs == 2);
   assert(panvk_mem_stats.dev_tls_retired_B == 64);
   dev_tls_release(&a);
   assert(first->refs == 1 && !destroyed);
   dev_tls_release(&b);
   assert(!first->refs && second->refs == 1 && destroyed == 1);
   panvk_priv_bo_unref(second);
   assert(destroyed == 2);
}
int main(void)
{
   for (unsigned i = 0; i < 13; i++) {
      pid_t child = fork();
      assert(child >= 0);
      if (!child) { check(i); _exit(0); }
      int status;
      assert(waitpid(child, &status, 0) == child);
      assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
   }
   return 0;
}
""")

    def test_device_tls_shrink_option_threadsafe(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_buffer.c").read_text()
        match = re.search(
            r"static uint64_t\ndev_tls_shrink_ns\(void\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        flags = ("-pthread",)
        if os.environ.get("PANVK_TEST_TSAN") == "1":
            flags += ("-fsanitize=thread",)
        run_c(r"""
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#define p_atomic_read(p) __atomic_load_n(p, __ATOMIC_ACQUIRE)
#define p_atomic_set(p, v) __atomic_store_n(p, v, __ATOMIC_RELEASE)
#define os_get_option(name) "100"
#define mesa_logw(...) abort()
""" + match.group() + r"""
static void *read_option(void *unused)
{
   (void)unused;
   for (unsigned i = 0; i < 10000; i++)
      assert(dev_tls_shrink_ns() == UINT64_C(100000000));
   return NULL;
}
int main(void)
{
   pthread_t threads[16];
   for (unsigned i = 0; i < 16; i++)
      assert(!pthread_create(&threads[i], NULL, read_option, NULL));
   for (unsigned i = 0; i < 16; i++)
      assert(!pthread_join(threads[i], NULL));
   return 0;
}
""", cc_args=flags)

    def test_present_logging_results_intervals_and_lifetime(self):
        source = (MESA / "src/panfrost/vulkan/panvk_wsi.c").read_text()
        start = source.index("static int panvk_fps_state;")
        flags = ("-pthread",)
        if os.environ.get("PANVK_TEST_TSAN") == "1":
            flags += ("-fsanitize=thread",)
        run_c(r"""
#include <assert.h>
#include <errno.h>
#include <inttypes.h>
#include <limits.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#define VK_USE_PLATFORM_ANDROID_KHR
#define VKAPI_ATTR
#define VKAPI_CALL
#define VK_SUCCESS 0
#define VK_SUBOPTIMAL_KHR 1000001003
#define VK_ERROR_OUT_OF_DATE_KHR -1000001004
#define VK_NULL_HANDLE NULL
#define PANVK_KBASE_RELEASE "test"
#define PACKAGE_VERSION "27"
#define MESA_GIT_SHA1 ""
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define MAX2(a, b) ((a) > (b) ? (a) : (b))
#define MIN2(a, b) ((a) < (b) ? (a) : (b))
#define likely(x) (x)
#define unlikely(x) (x)
#define os_get_option(name) getenv(name)
#define p_atomic_read(p) __atomic_load_n(p, __ATOMIC_ACQUIRE)
#define p_atomic_read_relaxed(p) __atomic_load_n(p, __ATOMIC_RELAXED)
#define p_atomic_set(p, v) __atomic_store_n(p, v, __ATOMIC_RELEASE)
#define mesa_logw(...) (++warnings)
#define mesa_logi(...) (++infos)
#define simple_mtx_lock(m) pthread_mutex_lock(m)
#define simple_mtx_unlock(m) pthread_mutex_unlock(m)
#define SIMPLE_MTX_INITIALIZER PTHREAD_MUTEX_INITIALIZER
typedef pthread_mutex_t simple_mtx_t;
typedef int VkResult;
typedef void *VkQueue, *VkDevice, *VkSwapchainKHR, *VkSemaphore, *VkImage;
typedef struct { int unused; } VkAllocationCallbacks;
typedef struct { uint32_t swapchainCount; VkResult *pResults; } VkPresentInfoKHR;
static unsigned warnings, infos, present_calls, destroy_calls;
static bool registration_fails;
static uint64_t fake_now;
static const char *program_path;
static VkResult fake_result, fake_results[16];
static int fake_atexit(void (*fn)(void))
{ (void)fn; return registration_fails ? -1 : 0; }
#define atexit(fn) fake_atexit(fn)
static int64_t os_time_get_nano(void) { return fake_now; }
__attribute__((unused)) static int64_t debug_get_num_option(const char *n, int64_t d)
{
   const char *value = getenv(n);
   if (!value) return d;
   char *end;
   long long parsed = strtoll(value, &end, 0);
   return end == value ? d : parsed;
}
static VkResult wsi_QueuePresentKHR(VkQueue q, const VkPresentInfoKHR *info)
{
   (void)q;
   present_calls++;
   if (info->pResults)
      for (uint32_t i = 0; i < info->swapchainCount; i++)
         info->pResults[i] = fake_results[i];
   return fake_result;
}
static void wsi_DestroySwapchainKHR(VkDevice d, VkSwapchainKHR s,
                                    const VkAllocationCallbacks *a)
{ (void)d; (void)s; (void)a; destroy_calls++; }
static VkResult vk_common_QueueSignalReleaseImageANDROID(
   VkQueue q, uint32_t count, const VkSemaphore *sems, VkImage image, int *fd)
{ (void)q; (void)count; (void)sems; (void)image; (void)fd; return fake_result; }
""" + source[start:] + r"""
static void *read_option(void *unused)
{
   (void)unused;
   for (unsigned i = 0; i < 1000; i++)
      assert(panvk_fps_enabled());
   return NULL;
}
static void check(unsigned which)
{
   VkPresentInfoKHR info = { .swapchainCount = 1 };
   if (which == 0) {
      assert(!unsetenv("PANVK_FPS_LOG"));
      assert(panvk_QueuePresentKHR(NULL, &info) == VK_SUCCESS);
      assert(panvk_fps_state == 1 && !panvk_fps.total && present_calls == 1);
      return;
   }
   char path[PATH_MAX];
   assert(snprintf(path, sizeof(path), "%s-fps-XXXXXX", program_path) > 0);
   int fd = mkstemp(path);
   assert(fd >= 0);
   assert(!close(fd));
   assert(!setenv("PANVK_FPS_LOG", path, 1));
   assert(!unsetenv("PANVK_FPS_LOG_MS"));
   if (which == 2) assert(!setenv("PANVK_FPS_LOG_MS", "bad", 1));
   if (which == 3)
      assert(!setenv("PANVK_FPS_LOG_MS", "18446744073709551615", 1));
   if (which == 6) registration_fails = true;
   if (which == 8) assert(!setenv("PANVK_FPS_LOG_MS", "0", 1));
   if (which == 9) assert(!setenv("PANVK_FPS_LOG", "/dev/full", 1));
   char expanded[PATH_MAX];
   if (which == 10) {
      char pattern[PATH_MAX];
      assert(snprintf(pattern, sizeof(pattern), "%s.%%p", path) > 0);
      assert(snprintf(expanded, sizeof(expanded), "%s.%d", path, (int)getpid()) > 0);
      assert(!setenv("PANVK_FPS_LOG", pattern, 1));
   }
   if (which == 7) {
      pthread_t threads[16];
      for (unsigned i = 0; i < 16; i++)
         assert(!pthread_create(&threads[i], NULL, read_option, NULL));
      for (unsigned i = 0; i < 16; i++)
         assert(!pthread_join(threads[i], NULL));
      assert(panvk_fps_state == 2);
      assert(!unlink(path));
      return;
   }
   fake_now = UINT64_C(1000000000);
   if (which == 11) {
      info.swapchainCount = 9;
      fake_result = VK_ERROR_OUT_OF_DATE_KHR;
      for (unsigned i = 0; i < 9; i++) fake_results[i] = fake_result;
      fake_results[8] = VK_SUCCESS;
      assert(panvk_QueuePresentKHR(NULL, &info) == fake_result);
      assert(panvk_fps.total == 1);
   } else if (which == 4) {
      VkResult results[2];
      info.swapchainCount = 2;
      info.pResults = results;
      fake_result = VK_ERROR_OUT_OF_DATE_KHR;
      fake_results[0] = VK_ERROR_OUT_OF_DATE_KHR;
      fake_results[1] = VK_SUCCESS;
      assert(panvk_QueuePresentKHR(NULL, &info) == fake_result);
      assert(results[0] == fake_result && results[1] == VK_SUCCESS);
      assert(panvk_fps.total == 1);
      info.pResults = NULL;
      fake_now += UINT64_C(100000000);
      assert(panvk_QueuePresentKHR(NULL, &info) == fake_result);
      assert(panvk_fps.total == 2);
   } else if (which == 5) {
      assert(panvk_QueueSignalReleaseImageANDROID(NULL, 0, NULL, NULL, NULL) ==
             VK_SUCCESS);
      fake_result = VK_ERROR_OUT_OF_DATE_KHR;
      assert(panvk_QueueSignalReleaseImageANDROID(NULL, 0, NULL, NULL, NULL) ==
             fake_result);
      assert(panvk_fps.total == 1);
   } else {
      assert(panvk_QueuePresentKHR(NULL, &info) == VK_SUCCESS);
      if (which == 2)
         assert(warnings == 1 && panvk_fps.interval_ns == UINT64_C(1000000000));
      if (which == 3)
         assert(warnings == 1 && panvk_fps.interval_ns > UINT64_C(1000000000));
      if (which == 6) assert(warnings == 1);
      if (which == 8) assert(panvk_fps.interval_ns == UINT64_C(100000000));
      if (which == 9) {
         assert(warnings >= 1 && !panvk_fps.fp);
         fake_now += UINT64_C(1000000000);
         assert(panvk_QueuePresentKHR(NULL, &info) == VK_SUCCESS);
         assert(infos >= 1);
      }
      if (which == 10)
         assert(!access(expanded, F_OK));
      if (which == 1) {
         fake_now += UINT64_C(500000000);
         fake_result = VK_SUBOPTIMAL_KHR;
         assert(panvk_QueuePresentKHR(NULL, &info) == fake_result);
         fake_now += UINT64_C(500000000);
         fake_result = VK_ERROR_OUT_OF_DATE_KHR;
         assert(panvk_QueuePresentKHR(NULL, &info) == fake_result);
         fake_now += UINT64_C(500000000);
         fake_result = VK_SUCCESS;
         assert(panvk_QueuePresentKHR(NULL, &info) == fake_result);
         assert(panvk_fps.total == 3);
         panvk_DestroySwapchainKHR(NULL, (void *)1, NULL);
         assert(destroy_calls == 1 && panvk_fps.summary_total == 3);
      }
   }
   panvk_fps_log_atexit();
   if (which == 10)
      assert(!unlink(expanded));
   if (which == 1) {
      FILE *fp = fopen(path, "r");
      assert(fp);
      char output[2048] = {0};
      assert(fread(output, 1, sizeof(output) - 1, fp) > 0);
      assert(!fclose(fp));
      assert(strstr(output, "frames=2 fps=1.3 avg_ms=750.00 max_ms=1000.00 total=3"));
      assert(strstr(output, "reason=swapchain"));
      assert(!strstr(output, "reason=exit"));
   }
   assert(!unlink(path));
}
int main(int argc, char **argv)
{
   assert(argc == 1);
   program_path = argv[0];
   for (unsigned i = 0; i < 12; i++) {
      pid_t child = fork();
      assert(child >= 0);
      if (!child) { check(i); _exit(0); }
      int status;
      assert(waitpid(child, &status, 0) == child);
      assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
   }
   return 0;
}
""", cc_args=flags)

    def test_lazy_utrace_allocation_failures(self):
        source = (MESA / "src/panfrost/vulkan/panvk_utrace.c").read_text()
        start = source.index("static VkResult\nget_utrace_heap_bo_locked(")
        end = source.index("\nvoid\npanvk_utrace_delete_buffer(", start)
        implementation = source[start:end]
        run_c(r"""
#include <assert.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>
#define VK_SUCCESS 0
#define VK_ERROR_OUT_OF_DEVICE_MEMORY -2
#define VK_SYSTEM_ALLOCATION_SCOPE_OBJECT 1
#define PANVK_MEM_UTRACE 1
#define simple_mtx_assert_locked(lock) ((void)(lock))
#define simple_mtx_lock(lock) ((void)(lock))
#define simple_mtx_unlock(lock) ((void)(lock))
#define mesa_loge(...) (++log_count)
typedef int VkResult;
struct fake_bo { uint64_t size; };
struct panvk_priv_bo {
   struct fake_bo *bo;
   struct { uint64_t dev; uint8_t *host; } addr;
};
struct panvk_device;
struct u_trace_context { struct panvk_device *dev; };
struct fake_heap { bool fail; unsigned allocations, frees; };
struct panvk_device {
   struct {
      struct u_trace_context utctx;
      struct panvk_priv_bo *copy_buf_heap_bo;
      struct fake_heap copy_buf_heap;
      int copy_buf_heap_lock;
   } utrace;
};
struct panvk_utrace_buf { uint8_t *host; uint64_t dev, size; };
static unsigned log_count;
static bool bo_fail, malloc_fail;
static uint8_t memory[128];
static struct fake_bo backing = { .size = sizeof(memory) };
static struct panvk_priv_bo bo = {
   .bo = &backing, .addr = { .dev = 4096, .host = memory },
};
static struct panvk_device *to_dev(struct u_trace_context *utctx)
{ return utctx->dev; }
static uint32_t get_utrace_clone_mem_size(void) { return 128; }
static VkResult panvk_priv_bo_create_kind(
   struct panvk_device *dev, uint64_t size, unsigned flags, int scope,
   const char *label, struct panvk_priv_bo **out, int kind)
{
   (void)dev; (void)size; (void)flags; (void)scope; (void)label; (void)kind;
   if (bo_fail) return VK_ERROR_OUT_OF_DEVICE_MEMORY;
   *out = &bo;
   return VK_SUCCESS;
}
static void util_vma_heap_init(struct fake_heap *heap, uint64_t addr, uint64_t size)
{ (void)heap; (void)addr; (void)size; }
static uint64_t util_vma_heap_alloc(struct fake_heap *heap, uint64_t size,
                                    uint64_t alignment)
{
   (void)size; (void)alignment;
   heap->allocations++;
   return heap->fail ? 0 : 4096;
}
__attribute__((unused)) static void
util_vma_heap_free(struct fake_heap *heap, uint64_t addr, uint64_t size)
{ assert(addr == 4096 && size == 32); heap->frees++; }
static void *test_malloc(size_t size) { return malloc_fail ? NULL : malloc(size); }
#define malloc(size) test_malloc(size)
""" + implementation + r"""
#undef malloc
static void check(unsigned which)
{
   struct panvk_device dev = {0};
   dev.utrace.utctx.dev = &dev;
   bo_fail = which == 0;
   dev.utrace.copy_buf_heap.fail = which == 1;
   malloc_fail = which == 2;
   memset(memory, 0xff, sizeof(memory));
   struct panvk_utrace_buf *buf =
      panvk_utrace_create_buffer(&dev.utrace.utctx, 32);
   if (which == 3) {
      assert(buf && buf->dev == 4096 && buf->host == memory && buf->size == 32);
      assert(memory[0] == 0 && memory[31] == 0 && memory[32] == 0xff);
      assert(!log_count && !dev.utrace.copy_buf_heap.frees);
      free(buf);
   } else {
      assert(!buf && log_count);
      assert(dev.utrace.copy_buf_heap.allocations == (which != 0));
      assert(dev.utrace.copy_buf_heap.frees == (which == 2));
   }
}
int main(void)
{
   for (unsigned i = 0; i < 4; i++) {
      pid_t child = fork();
      assert(child >= 0);
      if (!child) { check(i); _exit(0); }
      int status;
      assert(waitpid(child, &status, 0) == child);
      assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
   }
   return 0;
}
""")

    def test_budget_headroom_and_usage_do_not_wrap(self):
        source = (MESA / "src/panfrost/vulkan/panvk_physical_device.c").read_text()
        start = source.index("         static int honest = -1;")
        end = source.index("         /* From the Vulkan", start)
        implementation = source[start:end]
        option = re.search(
            r"static uint64_t\npanvk_budget_mib_option\(.*?\n\}", source, re.DOTALL,
        )
        option = option.group() if option else ""
        common = (MESA / "src/vulkan/runtime/vk_physical_device.h").read_text()
        budget_helper = re.search(
            r"static inline uint64_t\nvk_physical_device_heap_budget"
            r"\([^)]*\)\n\{.*?\n\}", common, re.DOTALL,
        )
        self.assertIsNotNone(budget_helper)
        fixture = r"""
#include <assert.h>
#include <ctype.h>
#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>
#define MAX2(a, b) ((a) > (b) ? (a) : (b))
#define MIN2(a, b) ((a) < (b) ? (a) : (b))
#define ROUND_DOWN_TO(v, a) ((v) & ~((uint64_t)(a) - 1))
#define p_atomic_read(p) __atomic_load_n(p, __ATOMIC_ACQUIRE)
#define p_atomic_read_relaxed(p) __atomic_load_n(p, __ATOMIC_RELAXED)
#define p_atomic_set(p, v) __atomic_store_n(p, v, __ATOMIC_RELEASE)
#define os_get_option(name) getenv(name)
#define mesa_logw(...) (++warnings)
#define PANVK_MEM_KIND_COUNT 2
static unsigned warnings;
struct vk_memory_budget { uint64_t internal; };
struct panvk_physical_device {
   struct { struct vk_memory_budget *budget; } memory;
   uint64_t available;
};
static struct { uint64_t bytes[PANVK_MEM_KIND_COUNT]; } panvk_mem_stats;
struct report { uint64_t heapUsage[1], heapBudget[1]; };
__attribute__((unused)) static int64_t
debug_get_num_option(const char *name, int64_t fallback)
{
   const char *value = getenv(name);
   return value ? strtoll(value, NULL, 0) : fallback;
}
__attribute__((unused)) static uint64_t
vk_memory_budget_internal_used(struct vk_memory_budget *budget, unsigned heap)
{ assert(!heap); return budget->internal; }
static uint64_t panvk_available_system_memory(struct panvk_physical_device *pdev)
{ return pdev->available; }
""" + budget_helper.group() + "\n" + option + r"""
static struct report query(uint64_t used, uint64_t private_bytes,
                           uint64_t available_bytes, uint64_t heap_size)
{
   struct vk_memory_budget budget = { .internal = private_bytes };
   struct panvk_physical_device dev = { .memory.budget = &budget,
                                        .available = available_bytes };
   struct panvk_physical_device *physical_device = &dev;
   struct report report = {0}, *p = &report;
   p->heapUsage[0] = used;
   panvk_mem_stats.bytes[0] = private_bytes;
""" + implementation + r"""
   return report;
}
static void check(unsigned which)
{
   const uint64_t mib = UINT64_C(1) << 20;
   unsetenv("PANVK_MEM_BUDGET");
   unsetenv("PANVK_MEM_BUDGET_HEADROOM_MB");
   unsetenv("PANVK_MEM_RESERVE_MB");
   if (which == 1 || which == 13)
      assert(!setenv("PANVK_MEM_BUDGET", "honest", 1));
   if (which == 2 || which == 18 || which == 22)
      assert(!setenv("PANVK_MEM_BUDGET", "legacy", 1));
   if (which == 3 || which == 19 || which == 21)
      assert(!setenv("PANVK_MEM_RESERVE_MB", "0", 1));
   if (which == 4 || which == 18)
      assert(!setenv("PANVK_MEM_RESERVE_MB", "1024", 1));
   if (which == 5)
      assert(!setenv("PANVK_MEM_RESERVE_MB", "18446744073709551615", 1));
   if (which == 20)
      assert(!setenv("PANVK_MEM_RESERVE_MB", "18446744073709551616", 1));
   if (which == 7)
      assert(!setenv("PANVK_MEM_BUDGET_HEADROOM_MB", "512", 1));
   if (which == 8)
      assert(!setenv("PANVK_MEM_BUDGET_HEADROOM_MB", "9223372036854775807", 1));
   if (which == 9)
      assert(!setenv("PANVK_MEM_BUDGET_HEADROOM_MB", "-1", 1));
   if (which == 10)
      assert(!setenv("PANVK_MEM_BUDGET_HEADROOM_MB", "12bad", 1));
   if (which == 11)
      assert(!setenv("PANVK_MEM_RESERVE_MB", "-1", 1));
   if (which == 12)
      assert(!setenv("PANVK_MEM_BUDGET", "incorrect", 1));
   if (which == 16)
      assert(!setenv("PANVK_MEM_BUDGET_HEADROOM_MB", "", 1));
   if (which == 17)
      assert(!setenv("PANVK_MEM_BUDGET_HEADROOM_MB", "18446744073709551616", 1));
   if (which == 19)
      assert(!setenv("PANVK_MEM_BUDGET_HEADROOM_MB", "0", 1));
   struct report r;
   if (which == 13) {
      r = query(UINT64_MAX - 8, 16, 0, 16 * mib);
      assert(r.heapUsage[0] == UINT64_MAX && r.heapBudget[0] == 16 * mib);
   } else if (which == 14) {
      r = query(UINT64_MAX - 128, 0, 1024 * mib, 16 * mib);
      assert(r.heapBudget[0] == 16 * mib);
   } else if (which == 15) {
      r = query(0, 0, 0, 1);
      assert(!r.heapUsage[0] && r.heapBudget[0] == 1 && !warnings);
   } else if (which == 21 || which == 22) {
      r = query(0, 0, UINT64_MAX, UINT64_MAX);
      assert(!r.heapUsage[0] && r.heapBudget[0] > UINT64_MAX / 2 && !warnings);
   } else {
      r = query(2 * mib, 3 * mib, (which == 6 ? 8 : 512) * mib, 1024 * mib);
#ifdef __ANDROID__
      const uint64_t default_budget = 5;
#else
      const uint64_t default_budget = 222;
#endif
      uint64_t expected = default_budget;
      if (which == 2 || which == 18) expected = 462;
      if (which == 3 || which == 19) expected = 440;
      if (which == 4 || which == 5 || which == 6) expected = 5;
      if (which == 7) expected = 517;
      if (which == 8) expected = 1024;
      assert(r.heapUsage[0] == (which == 2 || which == 18 ? 2 : 5) * mib);
      assert(r.heapBudget[0] == expected * mib);
      assert(warnings == (which == 5 || (which >= 8 && which <= 12) ||
                          which == 16 || which == 17 || which == 20));
   }
}
int main(void)
{
   for (unsigned i = 0; i < 23; i++) {
      pid_t child = fork();
      assert(child >= 0);
      if (!child) { check(i); _exit(0); }
      int status;
      assert(waitpid(child, &status, 0) == child);
      assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
   }
   return 0;
}
"""
        for android in (False, True):
            with self.subTest(android=android):
                run_c(fixture, cc_args=("-D__ANDROID__",) if android else ())

    def test_private_budget_accounting_is_keyed_and_separate(self):
        source = (MESA / "src/panfrost/vulkan/panvk_priv_bo.c").read_text()
        header = (MESA / "src/vulkan/runtime/vk_memory.h").read_text()
        stats_header = (MESA / "src/panfrost/vulkan/panvk_priv_bo.h").read_text()
        self.assertTrue("vk_memory_budget_internal_used" in header,
                        "missing per-key internal budget accounting")
        match = re.search(
            r"static void\npanvk_mem_account\(.*?\n\}", source, re.DOTALL,
        )
        peak = re.search(
            r"static inline void\npanvk_mem_stat_max\([^)]*\)\n\{.*?\n\}",
            stats_header, re.DOTALL,
        )
        self.assertIsNotNone(match)
        self.assertIsNotNone(peak)
        flags = (
            str(MESA / "src/vulkan/runtime/vk_memory.c"),
            str(MESA / "src/util/simple_mtx.c"),
            str(MESA / "src/util/u_call_once.c"),
            "-I" + str(MESA / "src"), "-I" + str(MESA / "include"), "-pthread",
            "-DHAVE_PTHREAD", "-DHAVE_STRUCT_TIMESPEC", "-DHAVE_THRD_CREATE",
        )
        if os.environ.get("PANVK_TEST_TSAN") == "1":
            flags += ("-fsanitize=thread",)
        run_c(r"""
#include <assert.h>
#include <pthread.h>
#include <stdint.h>
#include "vulkan/runtime/vk_memory.h"
enum panvk_mem_kind { PANVK_MEM_TEST, PANVK_MEM_KIND_COUNT };
struct {
   uint64_t bytes[PANVK_MEM_KIND_COUNT], peak[PANVK_MEM_KIND_COUNT];
   uint64_t count[PANVK_MEM_KIND_COUNT];
} panvk_mem_stats;
struct panvk_physical_device { struct { struct vk_memory_budget *budget; } memory; };
struct panvk_device { struct { struct panvk_physical_device *physical; } vk; };
#define to_panvk_physical_device(physical) (physical)
""" + peak.group() + "\n" + match.group() + r"""
static void *add_internal(void *data)
{
   struct vk_memory_budget *budget = data;
   for (unsigned i = 0; i < 1000; i++)
      vk_memory_budget_add_internal(budget, 0, 1);
   return NULL;
}
int main(void)
{
   struct vk_memory_budget *first = vk_memory_budget_acquire(99);
   struct vk_memory_budget *same = vk_memory_budget_acquire(99);
   struct vk_memory_budget *other = vk_memory_budget_acquire(100);
   assert(first && first == same && other && first != other);
   struct panvk_physical_device a = { .memory.budget = first };
   struct panvk_physical_device b = { .memory.budget = same };
   struct panvk_physical_device c = { .memory.budget = other };
   struct panvk_device da = { .vk.physical = &a };
   struct panvk_device db = { .vk.physical = &b };
   struct panvk_device dc = { .vk.physical = &c };
   vk_memory_budget_add(first, 0, 1000);
   panvk_mem_account(&da, PANVK_MEM_TEST, 40);
   panvk_mem_account(&db, PANVK_MEM_TEST, 60);
   panvk_mem_account(&dc, PANVK_MEM_TEST, 7);
   assert(vk_memory_budget_internal_used(first, 0) == 100);
   assert(vk_memory_budget_internal_used(other, 0) == 7);
   assert(vk_memory_budget_used(first, 0) == 1000);
   panvk_mem_account(&da, PANVK_MEM_TEST, -40);
   panvk_mem_account(&db, PANVK_MEM_TEST, -60);
   panvk_mem_account(&dc, PANVK_MEM_TEST, -7);
   assert(!vk_memory_budget_internal_used(first, 0));
   assert(!vk_memory_budget_internal_used(other, 0));
   assert(vk_memory_budget_used(first, 0) == 1000);
   pthread_t threads[8];
   for (unsigned i = 0; i < 8; i++)
      assert(!pthread_create(&threads[i], NULL, add_internal, first));
   for (unsigned i = 0; i < 8; i++)
      assert(!pthread_join(threads[i], NULL));
   assert(vk_memory_budget_internal_used(first, 0) == 8000);
   assert(!vk_memory_budget_internal_used(other, 0));
   vk_memory_budget_sub_internal(first, 0, 8000);
   vk_memory_budget_release(same);
   vk_memory_budget_release(first);
   vk_memory_budget_release(other);
   return 0;
}
""", cc_args=flags)

    def test_available_memory_cache_and_query_failure(self):
        source = (MESA / "src/panfrost/vulkan/panvk_physical_device.c").read_text()
        match = re.search(
            r"static uint64_t\npanvk_available_system_memory\(.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#define p_atomic_read(p) __atomic_load_n(p, __ATOMIC_ACQUIRE)
#define p_atomic_set(p, v) __atomic_store_n(p, v, __ATOMIC_RELEASE)
#define mesa_logw(...) (++warnings)
struct panvk_physical_device { struct { uint64_t available, available_ns; } memory; };
static uint64_t now, available;
static unsigned queries, warnings;
static bool query_fails;
static uint64_t os_time_get_nano(void) { return now; }
static bool os_get_available_system_memory(uint64_t *value)
{
   queries++;
   if (query_fails) return false;
   *value = available;
   return true;
}
""" + match.group() + r"""
int main(void)
{
   struct panvk_physical_device pdev = {0};
   now = 1000000000;
   available = 100;
   assert(panvk_available_system_memory(&pdev) == 100 && queries == 1);
   now += 99999999;
   available = 200;
   assert(panvk_available_system_memory(&pdev) == 100 && queries == 1);
   now++;
   assert(panvk_available_system_memory(&pdev) == 200 && queries == 2);
   now += 100000000;
   query_fails = true;
   assert(!panvk_available_system_memory(&pdev) && queries == 3 && warnings == 1);
   query_fails = false;
   available = 300;
   assert(panvk_available_system_memory(&pdev) == 300 && queries == 4);
   return 0;
}
""")

    def test_bc_batch_option_rejects_invalid_values(self):
        source = (MESA / "src/panfrost/vulkan/panvk_vX_cmd_meta.c").read_text()
        match = re.search(
            r"static uint32_t\nbc_xcode_batch_max\(void\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        run_c(r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>
#define p_atomic_read(p) (*(p))
#define p_atomic_set(p, v) (*(p) = (v))
static unsigned warnings;
#define mesa_logw(...) (warnings++)
static const char *os_get_option(const char *name) { return getenv(name); }
""" + match.group() + r"""
static void check(const char *value, uint32_t expected, bool warn)
{
   pid_t child = fork();
   assert(child >= 0);
   if (!child) {
      if (value) setenv("PANVK_BC_LM_BATCH", value, 1);
      else unsetenv("PANVK_BC_LM_BATCH");
      uint32_t result = bc_xcode_batch_max();
      _exit(result == expected && warnings == warn ? 0 : 1);
   }
   int status;
   assert(waitpid(child, &status, 0) == child);
   assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
}
int main(void)
{
   check(NULL, 4096, false);
   check("0", 0, false);
   check("16", 16, false);
   check("0x1000", 4096, false);
   check("4294967295", UINT32_MAX, false);
   check("", 4096, true);
   check("invalid", 4096, true);
   check("4extra", 4096, true);
   check("-1", 4096, true);
   check("4294967296", 4096, true);
   check("999999999999999999999999999", 4096, true);
   return 0;
}
""")

    def test_bc_batch_respects_dispatch_limits_and_preserves_regions(self):
        source = (MESA / "src/panfrost/vulkan/panvk_vX_cmd_meta.c").read_text()
        start = source.find("struct panvk_bc_xcode_batch_tab {")
        self.assertNotEqual(start, -1, "batch implementation missing")
        end = source.index("/* All-zero BC blocks", start)
        batch = source[start:end]
        start = source.index("struct panvk_bc_xcode_push {")
        push = source[start:source.index("};", start) + 2]
        start = source.index("static struct bc_decode_src\nbc_copy_region_src(")
        region_src = source[start:source.index("\n}", start) + 2]
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define BC_XCODE_BATCH_LEVELS 16
#define DIV_ROUND_UP(a, b) (((a) + (b) - 1) / (b))
#define MIN2(a, b) ((a) < (b) ? (a) : (b))
#define MAX2(a, b) ((a) > (b) ? (a) : (b))
#define BITFIELD64_BIT(n) (1ull << (n))
#define VK_IMAGE_TYPE_2D 1
#define VK_PIPELINE_BIND_POINT_COMPUTE 0
#define VK_SHADER_STAGE_COMPUTE_BIT 1
#define VK_SUCCESS 0
#define VK_ERROR_OUT_OF_DEVICE_MEMORY -2
typedef int VkResult;
typedef uintptr_t VkPipelineLayout, VkPipeline;
typedef void *VkCommandBuffer;
typedef struct { uint32_t mipLevel, baseArrayLayer, layerCount; }
   VkImageSubresourceLayers;
typedef struct { int32_t x, y, z; } VkOffset3D;
typedef struct { uint32_t width, height, depth; } VkExtent3D;
typedef struct {
   VkImageSubresourceLayers imageSubresource;
   VkOffset3D imageOffset;
   VkExtent3D imageExtent;
   struct { uint64_t address; } addressRange;
   uint32_t addressRowLength, addressImageHeight;
} VkDeviceMemoryImageCopyKHR;
typedef struct {
   uint32_t regionCount;
   const VkDeviceMemoryImageCopyKHR *pRegions;
} VkCopyDeviceMemoryImageInfoKHR;
struct pan_image_slice_layout {
   uint64_t offset_B;
   struct { uint32_t row_stride_B; } tiled_or_linear;
};
struct pan_image_layout {
   uint64_t array_stride_B;
   struct pan_image_slice_layout slices[16];
};
struct vk_image { int image_type, format; VkExtent3D extent; };
struct panvk_image {
   struct vk_image vk;
   struct { struct { uint64_t base; struct pan_image_layout layout; } plane; }
      bc_decoded;
   int shader;
};
struct bc_decode_src { uint64_t addr; uint32_t row_B, slice_B; };
""" + push + r"""
struct vk_device_dispatch_table {
   void (*CmdBindPipeline)(VkCommandBuffer, int, VkPipeline);
   void (*CmdPushConstants)(VkCommandBuffer, VkPipelineLayout, int,
                            uint32_t, uint32_t, const void *);
   void (*CmdDispatch)(VkCommandBuffer, uint32_t, uint32_t, uint32_t);
};
struct panvk_physical_device {
   struct { struct { uint32_t maxComputeWorkGroupCount[3]; } properties; } vk;
};
struct vk_device {
   void *physical;
   struct vk_device_dispatch_table dispatch_table;
};
struct panvk_device { struct vk_device vk; };
struct vk_cmd_buffer { struct { struct vk_device *device; } base; int error; };
struct panvk_cmd_buffer { struct vk_cmd_buffer vk; };
struct pan_ptr { void *cpu; uint64_t gpu; };
enum bc_xcode_shader { BC_XCODE_ETC2, BC_XCODE_ASTC };
static uint32_t limit = 4096, wg_x = 8, wg_y = 8, dispatches, groups;
static int fail_pipeline, fail_lut, fail_alloc;
static struct panvk_bc_xcode_push last_push;
static _Alignas(16) unsigned char storage[1024];
#define to_panvk_device(d) ((struct panvk_device *)(d))
#define to_panvk_physical_device(d) ((struct panvk_physical_device *)(d))
#define panvk_cmd_buffer_to_handle(c) ((VkCommandBuffer)(c))
#define panvk_cmd_alloc_dev_mem(c, pool, size, align) alloc_table((c), (size))
static uint32_t bc_xcode_batch_max(void) { return limit; }
static void bc_xcode_wg(uint32_t wg[2]) { wg[0] = wg_x; wg[1] = wg_y; }
static enum bc_xcode_shader bc_xcode_shader(const struct panvk_image *img)
{ return img->shader; }
static uint32_t bc_xcode_mode(int format) { return format; }
static uint32_t vk_image_subresource_layer_count(
   const struct vk_image *img, const VkImageSubresourceLayers *sub)
{ (void)img; return sub->layerCount; }
static VkExtent3D vk_image_mip_level_extent(const struct vk_image *img, uint32_t l)
{
   return (VkExtent3D){MAX2(img->extent.width >> l, 1),
                       MAX2(img->extent.height >> l, 1), 1};
}
static struct bc_decode_src bc_raw_plane_src(
   const struct panvk_image *img, const VkImageSubresourceLayers *sub,
   VkOffset3D offset)
{
   (void)img; (void)offset;
   return (struct bc_decode_src){0x300000000ull + 4096 * sub->baseArrayLayer,
                                 1024, 0};
}
static void vk_command_buffer_set_error(struct vk_cmd_buffer *cmd, int error)
{ cmd->error = error; }
static VkResult get_bc_xcode_pipeline(struct panvk_device *dev,
   enum bc_xcode_shader shader, uint32_t mode, bool batch,
   VkPipelineLayout *layout, VkPipeline *pipeline)
{
   (void)dev; (void)mode; assert(shader == BC_XCODE_ETC2 && batch);
   *layout = 1; *pipeline = 2;
   return fail_pipeline ? -1 : VK_SUCCESS;
}
static uint64_t bc_eac_lut_addr(struct panvk_device *dev, uint32_t mode)
{ (void)dev; (void)mode; return fail_lut ? UINT64_MAX : 0x400000000ull; }
static struct pan_ptr alloc_table(struct panvk_cmd_buffer *cmd, size_t size)
{
   assert(size <= sizeof(storage));
   if (fail_alloc) {
      cmd->vk.error = VK_ERROR_OUT_OF_DEVICE_MEMORY;
      return (struct pan_ptr){0};
   }
   return (struct pan_ptr){storage, (uintptr_t)storage};
}
static void bind_pipeline(VkCommandBuffer cmd, int point, VkPipeline pipeline)
{ (void)cmd; (void)point; assert(pipeline == 2); }
static void push_constants(VkCommandBuffer cmd, VkPipelineLayout layout,
                           int stages, uint32_t offset, uint32_t size,
                           const void *value)
{
   (void)cmd; (void)stages; assert(layout == 1 && offset == 0);
   assert(size == sizeof(last_push)); memcpy(&last_push, value, size);
}
static void dispatch(VkCommandBuffer cmd, uint32_t x, uint32_t y, uint32_t z)
{ (void)cmd; assert(y == 1 && z == 1); dispatches++; groups = x; }
""" + batch + "\n" + region_src + r"""
int main(void)
{
   struct panvk_physical_device physical = { .vk.properties.maxComputeWorkGroupCount =
                                             {65535, 65535, 65535} };
   struct panvk_device dev = { .vk = { .physical = &physical,
      .dispatch_table = {bind_pipeline, push_constants, dispatch} } };
   struct panvk_cmd_buffer cmd = { .vk.base.device = &dev.vk };
   struct panvk_image image = { .vk = {VK_IMAGE_TYPE_2D, 2, {256, 256, 1}},
      .bc_decoded.plane = {.base = 0x200000000ull,
                           .layout = {.array_stride_B = 65536}} };
   image.bc_decoded.plane.layout.slices[0].tiled_or_linear.row_stride_B = 4096;
   VkDeviceMemoryImageCopyKHR regions[66] = {0};
   struct bc_decode_src srcs[66];
   for (uint32_t i = 0; i < 66; i++) {
      regions[i].imageSubresource = (VkImageSubresourceLayers){0, i, 1};
      regions[i].imageExtent = image.vk.extent;
      srcs[i] = (struct bc_decode_src){0x100000000ull + i * 8192, 1024, 0};
   }
   VkCopyDeviceMemoryImageInfoKHR info = {16, regions};
   uint64_t done = bc_xcode_batch(&cmd, &image, &info, srcs, true);
   assert(done == 0xffff && dispatches == 1 && groups == 1024);
   struct panvk_bc_xcode_batch_tab *tab = (void *)storage;
   assert(last_push.bw == 65536 && last_push.bh == 16);
   assert(tab->first[0] == 0 && tab->first[15] == 15 * 4096);
   assert(tab->lvl[15].src[0] == 15 * 8192 && tab->lvl[15].src[1] == 1);
   assert(tab->lvl[15].dst[0] == 15 * 65536 && tab->lvl[15].dst[1] == 2);
   assert(tab->lvl[15].raw[0] == 15 * 4096 && tab->lvl[15].raw[1] == 3);
   assert(tab->lvl[15].bw == 64 && tab->lvl[15].src_row_B == 1024);
   dispatches = groups = 0; wg_x = wg_y = 1;
   done = bc_xcode_batch(&cmd, &image, &info, srcs, false);
   assert(!dispatches || groups <= physical.vk.properties.maxComputeWorkGroupCount[0]);
   assert((done == 0) == (dispatches == 0));
   regions[0].imageOffset.x = 4;
   assert(!bc_xcode_batchable(&image, &regions[0], limit));
   regions[0].imageOffset.x = 0;
   regions[0].imageSubresource.layerCount = 2;
   assert(!bc_xcode_batchable(&image, &regions[0], limit));
   regions[0].imageSubresource.layerCount = 1;
   regions[0].imageExtent.width--;
   assert(!bc_xcode_batchable(&image, &regions[0], limit));
   assert(!bc_xcode_batchable(&image, &regions[1], 0));
   regions[0].imageExtent.width++;
   image.shader = BC_XCODE_ASTC;
   assert(!bc_xcode_batchable(&image, &regions[1], limit));
   image.shader = BC_XCODE_ETC2;
   image.vk.image_type = 2;
   assert(!bc_xcode_batchable(&image, &regions[1], limit));
   image.vk.image_type = VK_IMAGE_TYPE_2D;
   info.regionCount = 2; wg_x = wg_y = 8;
   physical.vk.properties.maxComputeWorkGroupCount[0] = 128;
   dispatches = 0;
   done = bc_xcode_batch(&cmd, &image, &info, srcs, false);
   assert(done == 3 && dispatches == 1 && groups == 128);
   info.regionCount = 3; dispatches = 0;
   done = bc_xcode_batch(&cmd, &image, &info, srcs, false);
   assert(!dispatches || groups <= 128);
   assert((done == 0) == (dispatches == 0));
   physical.vk.properties.maxComputeWorkGroupCount[0] = 65535;
   info.regionCount = 66; dispatches = 0;
   done = bc_xcode_batch(&cmd, &image, &info, srcs, false);
   assert(done == 0xffff && dispatches == 1);
   image.vk.extent = (VkExtent3D){100, 60, 1};
   regions[0].imageExtent = image.vk.extent;
   regions[0].addressRange.address = 0x123456789ull;
   struct bc_decode_src src = bc_copy_region_src(&regions[0], 8);
   assert(src.addr == 0x123456789ull && src.row_B == 200 && src.slice_B == 3000);
   regions[0].addressRowLength = 104;
   regions[0].addressImageHeight = 64;
   src = bc_copy_region_src(&regions[0], 8);
   assert(src.row_B == 208 && src.slice_B == 3328);
   regions[1].imageSubresource.mipLevel = 1;
   regions[1].imageExtent = (VkExtent3D){50, 30, 1};
   info.regionCount = 2; dispatches = 0;
   done = bc_xcode_batch(&cmd, &image, &info, srcs, false);
   assert(done == 3 && dispatches == 1 && groups == 8);
   assert(tab->first[1] == 375 && tab->lvl[1].bw == 13);
   fail_pipeline = 1; cmd.vk.error = 0;
   assert(bc_xcode_batch(&cmd, &image, &info, srcs, false) == 0);
   assert(cmd.vk.error != 0);
   fail_pipeline = 0; fail_lut = 1; cmd.vk.error = 0;
   assert(bc_xcode_batch(&cmd, &image, &info, srcs, false) == 0);
   assert(cmd.vk.error == VK_ERROR_OUT_OF_DEVICE_MEMORY);
   fail_lut = 0; fail_alloc = 1; cmd.vk.error = 0;
   assert(bc_xcode_batch(&cmd, &image, &info, srcs, false) == 0);
   assert(cmd.vk.error == VK_ERROR_OUT_OF_DEVICE_MEMORY);
   return 0;
}
""")

    def test_bc_batch_shader_matches_per_region_addressing(self):
        shader = (MESA / "src/panfrost/vulkan/bc/panvk_bc_etc2.comp").read_text()
        address = re.search(
            r"uvec2\naddr_mad\([^)]*\)\n\{.*?\n\}", shader, re.DOTALL,
        )
        main = re.search(r"void\nmain\(\)\n\{.*?\n\}", shader, re.DOTALL)
        self.assertIsNotNone(address)
        self.assertIsNotNone(main)
        self.assertIn("XC_BATCH", main.group())
        body = address.group() + "\n" + main.group().replace(
            "void\nmain()", "void shader_main()",
        )
        body = body.replace(
            "uvec4(In2(sa).data[x], 0u, 0u)",
            "uvec4(In2(sa).data[x][0], In2(sa).data[x][1], 0u, 0u)",
        )
        body = re.sub(r"\b(\w+)\.xy\b", r"uvec2(\1[0], \1[1])", body)
        body = re.sub(r"\b(\w+)\.zw\b", r"uvec2(\1[2], \1[3])", body)
        components = {"x": 0, "y": 1, "z": 2, "w": 3}
        body = re.sub(
            r"\.([xyzw])\b", lambda m: f"[{components[m.group(1)]}]", body,
        )
        program = r"""
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <vector>
#include "glsl_shim.hpp"
#define UNROLL
#define U(x) uint(x)
typedef bufref<uvec2> In2;
typedef bufref<uvec4> In4;
typedef bufref<uvec2> Out2;
typedef bufref<uvec4> Out4;
typedef bufref<uvec4> BatchTab;
enum { XC_BC1_RGB, XC_BC1_RGBA, XC_BC2, XC_BC3,
       XC_BC4_U, XC_BC4_S, XC_BC5_U, XC_BC5_S };
uvec3 gl_GlobalInvocationID, gl_WorkGroupID, gl_WorkGroupSize;
uint gl_LocalInvocationIndex, XC_BATCH, XC_MODE, XC_OPTS;
struct {
   uvec2 src, dst, raw;
   uint src_row_B, src_slice_B, dst_row_B, dst_slice_B;
   uint raw_row_B, raw_slice_B, bx0, by0, bw, bh;
} registers;
uint g_out0, g_out1, g_out2, g_out3;
static void transcode_block(uint mode, uint a, uint b, uint c, uint d, uint opts)
{
   g_out0 = a ^ 0x12345678u ^ mode; g_out1 = b ^ 0x87654321u ^ opts;
   g_out2 = c ^ 0xa5a5a5a5u; g_out3 = d ^ 0x5a5a5a5au;
}
""" + body + r"""
struct Level {
   uint bw, bh, src_row, dst_row, raw_row;
   std::vector<uint32_t> src, old_dst, new_dst, old_raw, new_raw;
};
static void put_address(uint32_t *out, const void *ptr)
{
   uvec2 address = host_addr(ptr);
   out[0] = address[0]; out[1] = address[1];
}
static void compare(uint mode, bool keep_raw, uint count, uint wx, uint wy)
{
   const bool wide = !(mode == XC_BC1_RGB || mode == XC_BC1_RGBA ||
                       mode == XC_BC4_U || mode == XC_BC4_S);
   const uint bytes = wide ? 16 : 8;
   std::vector<Level> levels(count);
   alignas(16) uint32_t table[16 + 16 * 12] = {};
   uint total = 0, seed = 0x23456789u;
   for (uint i = 0; i < count; i++) {
      Level &l = levels[i];
      uint width = std::max(100u >> i, 1u), height = std::max(60u >> i, 1u);
      l.bw = (width + 3) / 4; l.bh = (height + 3) / 4;
      l.src_row = (l.bw + 2) * bytes;
      l.raw_row = (l.bw + 3) * bytes;
      l.dst_row = ((l.bw + 3) / 4) * 16 * bytes;
      l.src.resize(l.src_row * l.bh / 4);
      l.old_raw.assign(l.raw_row * l.bh / 4, 0xdeadbeefu);
      l.new_raw = l.old_raw;
      l.old_dst.assign(l.dst_row * ((l.bh + 3) / 4) / 4, 0xdeadbeefu);
      l.new_dst = l.old_dst;
      for (uint32_t &word : l.src) {
         seed = seed * 1664525u + 1013904223u;
         word = seed;
      }
      table[i] = total;
      total += l.bw * l.bh;
      uint32_t *entry = table + 16 + 12 * i;
      put_address(entry, l.src.data());
      put_address(entry + 2, l.new_dst.data());
      if (keep_raw) put_address(entry + 4, l.new_raw.data());
      entry[6] = l.src_row; entry[7] = l.dst_row;
      entry[8] = l.raw_row; entry[9] = l.bw;
   }
   XC_MODE = mode; XC_OPTS = 13; XC_BATCH = 0;
   for (Level &l : levels) {
      registers = {};
      registers.src = host_addr(l.src.data());
      registers.dst = host_addr(l.old_dst.data());
      if (keep_raw) registers.raw = host_addr(l.old_raw.data());
      registers.src_row_B = l.src_row; registers.dst_row_B = l.dst_row;
      registers.raw_row_B = l.raw_row; registers.bw = l.bw; registers.bh = l.bh;
      for (uint y = 0; y < (l.bh + 7) / 8 * 8; y++)
         for (uint x = 0; x < (l.bw + 7) / 8 * 8; x++) {
            gl_GlobalInvocationID = uvec3(x, y, 0);
            shader_main();
         }
   }
   registers = {};
   registers.src = host_addr(table); registers.bw = total; registers.bh = count;
   XC_BATCH = 1; gl_WorkGroupSize = uvec3(wx, wy, 1);
   const uint size = wx * wy;
   for (uint gi = 0; gi < (total + size - 1) / size * size; gi++) {
      gl_WorkGroupID = uvec3(gi / size, 0, 0);
      gl_LocalInvocationIndex = gi % size;
      shader_main();
   }
   for (const Level &l : levels) {
      assert(l.old_dst == l.new_dst);
      assert(l.old_raw == l.new_raw);
   }
}
int main(void)
{
   uvec2 carried = addr_mad(uvec2(0xfffffff0u, 3), 4, 16);
   assert(carried[0] == 0x30u && carried[1] == 4);
   const uint counts[] = {2, 6, 16};
   for (uint mode = XC_BC1_RGB; mode <= XC_BC5_S; mode++)
      for (uint raw = 0; raw < 2; raw++)
         for (uint count : counts) {
            compare(mode, raw, count, 1, 1);
            compare(mode, raw, count, 8, 8);
            compare(mode, raw, count, 16, 4);
         }
   return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="panvk-bc-batch-") as temp:
            code = Path(temp) / "test.cpp"
            binary = Path(temp) / "test"
            code.write_text(program)
            result = subprocess.run(
                [os.environ.get("CXX", "c++"), "-std=c++20", "-fwrapv", "-Wall",
                 "-Werror", f"-I{ROOT / 'tools/bc-glsl-host'}", str(code),
                 "-o", str(binary)], capture_output=True, text=True,
            )
            if result.returncode:
                raise AssertionError(result.stdout + result.stderr)
            subprocess.run([str(binary)], check=True, timeout=30)

    def test_bc_workgroup_rejects_overflowing_dimensions(self):
        source = (MESA / "src/panfrost/vulkan/panvk_vX_cmd_meta.c").read_text()
        match = re.search(
            r"static void\nbc_xcode_wg\(uint32_t wg\[2\]\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>
#define p_atomic_read(p) (*(p))
#define p_atomic_set(p, v) (*(p) = (v))
static unsigned warnings;
#define mesa_logw(...) (warnings++)
static const char *os_get_option(const char *name) { return getenv(name); }
""" + match.group() + r"""
static void check(const char *value, uint32_t x, uint32_t y, bool warn)
{
   pid_t child = fork();
   assert(child >= 0);
   if (!child) {
      if (value) setenv("PANVK_BC_LM_WG", value, 1);
      else unsetenv("PANVK_BC_LM_WG");
      uint32_t wg[2]; bc_xcode_wg(wg);
      _exit(wg[0] == x && wg[1] == y && warnings == warn ? 0 : 1);
   }
   int status;
   assert(waitpid(child, &status, 0) == child);
   assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
}
int main(void)
{
   check(NULL, 8, 8, false);
   check("1x1", 1, 1, false);
   check("16x16", 16, 16, false);
   check("17x16", 8, 8, true);
   check("65536x65536", 8, 8, true);
   return 0;
}
""")

    def test_bc_workgroup_concurrent_initialization(self):
        source = (MESA / "src/panfrost/vulkan/panvk_vX_cmd_meta.c").read_text()
        match = re.search(
            r"static void\nbc_xcode_wg\(uint32_t wg\[2\]\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        flags = ("-pthread",)
        if os.environ.get("PANVK_TEST_TSAN") == "1":
            flags += ("-fsanitize=thread",)
        run_c(r"""
#include <assert.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#define THREADS 8
#define p_atomic_read(p) __atomic_load_n(p, __ATOMIC_ACQUIRE)
#define p_atomic_set(p, v) __atomic_store_n(p, v, __ATOMIC_RELEASE)
#define mesa_logw(...) ((void)0)
static int entrants;
static const char *os_get_option(const char *name)
{
   (void)name;
   __atomic_add_fetch(&entrants, 1, __ATOMIC_SEQ_CST);
   while (__atomic_load_n(&entrants, __ATOMIC_SEQ_CST) != THREADS)
      sched_yield();
   return "8x8";
}
""" + match.group() + r"""
static void *read_workgroup(void *arg)
{
   (void)arg;
   uint32_t wg[2];
   bc_xcode_wg(wg);
   assert(wg[0] == 8 && wg[1] == 8);
   return NULL;
}
int main(void)
{
   pthread_t threads[THREADS];
   for (int i = 0; i < THREADS; i++)
      assert(!pthread_create(&threads[i], NULL, read_workgroup, NULL));
   for (int i = 0; i < THREADS; i++)
      assert(!pthread_join(threads[i], NULL));
   return 0;
}
""", cc_args=flags)

    def test_tess_precompiled_stack_metadata_needs_no_shader_upload(self):
        source = (MESA / "src/panfrost/vulkan/panvk_vX_precomp_cache.c").read_text()
        match = re.search(
            r"uint32_t\npanvk_per_arch\(precomp_cache_tls_size\)"
            r"\(.*?\n\}", source, re.DOTALL,
        )
        self.assertIsNotNone(match, "precompiled TLS metadata accessor missing")
        run_c(r"""
#include <assert.h>
#include <stdint.h>
#define panvk_per_arch(name) name
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
struct bifrost_precompiled_kernel_info {
   struct { uint32_t tls_size; } info;
};
struct panvk_precomp_cache {
   const uint32_t **programs;
   void *precomp[3];
};
""" + match.group() + r"""
int main(void)
{
   const struct bifrost_precompiled_kernel_info metadata[3] = {
      {.info.tls_size = 0},
      {.info.tls_size = 4096},
      {.info.tls_size = 5648},
   };
   const uint32_t *programs[3] = {
      (const uint32_t *)&metadata[0], (const uint32_t *)&metadata[1],
      (const uint32_t *)&metadata[2],
   };
   struct panvk_precomp_cache cache = {.programs = programs};
   assert(precomp_cache_tls_size(&cache, 0) == 0);
   assert(precomp_cache_tls_size(&cache, 1) == 4096);
   assert(precomp_cache_tls_size(&cache, 2) == 5648);
   assert(!cache.precomp[0] && !cache.precomp[1] && !cache.precomp[2]);
   return 0;
}
""")

    def test_tess_fused_generation_respects_precompiled_stack_limit(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        start = source.index("const bool fuse = dev->tess_opt.fuse;")
        end = source.index("const uint64_t prims_generated =", start)
        choice = source[start:end]
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#define panvk_per_arch(name) name
#define PANLIB_TESS_COUNT_DRAW(gen, domain) ((gen) * 3 + (domain))
struct panvk_device {
   struct { bool fuse; uint32_t fuse_gen_max; } tess_opt;
   void *precomp_cache;
};
struct panvk_draw_info {
   struct { uint32_t count; } vertex, instance;
};
static uint32_t tls_size, lookups, program;
__attribute__((unused)) static uint32_t
precomp_cache_tls_size(void *cache, uint32_t index)
{
   (void)cache;
   lookups++;
   program = index;
   return tls_size;
}
static bool choose(struct panvk_device *dev, const struct panvk_draw_info *draw,
                   uint32_t ps, uint32_t domain, bool indirect)
{
""" + choice + r"""
   return fuse_gen;
}
int main(void)
{
   struct panvk_device dev = { .tess_opt = {true, 16} };
   struct panvk_draw_info draw = {{32}, {2}};
   tls_size = 4097;
   assert(!choose(&dev, &draw, 4, 1, false));
   assert(lookups == 1 && program == 4);
   tls_size = 4096;
   assert(choose(&dev, &draw, 4, 0, false));
   assert(lookups == 2 && program == 3);
   tls_size = 0;
   assert(choose(&dev, &draw, 4, 2, false));
   assert(lookups == 3 && program == 5);
   dev.tess_opt.fuse = false;
   assert(!choose(&dev, &draw, 4, 0, false) && lookups == 3);
   dev.tess_opt.fuse = true;
   assert(!choose(&dev, &draw, 4, 0, true) && lookups == 3);
   draw.instance.count = 3;
   assert(!choose(&dev, &draw, 4, 0, false) && lookups == 3);
   draw.vertex.count = UINT32_MAX;
   draw.instance.count = 16;
   dev.tess_opt.fuse_gen_max = UINT32_MAX;
   assert(!choose(&dev, &draw, 4, 0, false) && lookups == 3);
   return 0;
}
""")

    def test_tessellation_combined_setup_matches_separate_steps(self):
        helper = (MESA / "src/panfrost/libpan/draw_helper.cl").read_text()
        fast = (MESA / "src/panfrost/libpan/tess_fast.cl").read_text()
        stats_start = helper.index("static inline void\npstats_add(")
        stats_end = helper.index("\n}\n", stats_start) + 3
        setup_start = helper.index("KERNEL(1)\npanlib_tess_setup(")
        setup_end = helper.index("\n}\n", helper.index("panlib_tess_step(", setup_start)) + 3
        fast_stats_start = fast.index("static inline void\ntess_pstats_add(")
        fast_stats_end = fast.index("\n}\n", fast_stats_start) + 3
        combined_start = fast.index("KERNEL(1)\npanlib_tess_setup_step(")
        combined_end = fast.index("\n}\n", combined_start) + 3
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define global
#define constant const
#define KERNEL(n) static void
#define PANLIB_CHUNK_MAX_INSTANCES 2048u
#define atomic_uint uint32_t
#define atomic_fetch_add(p, v) __atomic_fetch_add((p), (v), __ATOMIC_RELAXED)
#define min(a, b) ((a) < (b) ? (a) : (b))
#define max(a, b) ((a) > (b) ? (a) : (b))
struct poly_heap { uint32_t bottom; };
struct poly_tess_params {
   struct poly_heap *heap;
   uint32_t patches_per_instance, nr_patches;
};
struct panlib_tess_draw {
   struct poly_tess_params p;
   uint32_t in_draw[5], vs_draw[5], tcs_grid[3];
   uint32_t input_patch_size, max_patches, indexed;
   uint32_t patches_per_instance, instances, new_chunk, chunk_patches;
   uint32_t prim_base, idx_total, idx_cursor, prims_done, more;
   uint32_t chunk_vertex, chunk_instance;
   uint64_t total_patches, next_patch;
};
""" + helper[stats_start:stats_end] + "\n" + fast[fast_stats_start:fast_stats_end]
              + "\n" + helper[setup_start:setup_end] + "\n"
              + fast[combined_start:combined_end] + r"""
static void check_equal(struct panlib_tess_draw *a, struct panlib_tess_draw *b)
{
   assert(!memcmp(a->in_draw, b->in_draw, sizeof(a->in_draw)));
   assert(!memcmp(a->vs_draw, b->vs_draw, sizeof(a->vs_draw)));
   assert(!memcmp(a->tcs_grid, b->tcs_grid, sizeof(a->tcs_grid)));
   assert(a->patches_per_instance == b->patches_per_instance);
   assert(a->instances == b->instances && a->new_chunk == b->new_chunk);
   assert(a->chunk_patches == b->chunk_patches && a->prim_base == b->prim_base);
   assert(a->idx_total == b->idx_total && a->idx_cursor == b->idx_cursor);
   assert(a->prims_done == b->prims_done && a->more == b->more);
   assert(a->chunk_vertex == b->chunk_vertex && a->chunk_instance == b->chunk_instance);
   assert(a->total_patches == b->total_patches && a->next_patch == b->next_patch);
   assert(a->p.patches_per_instance == b->p.patches_per_instance);
   assert(a->p.nr_patches == b->p.nr_patches);
   assert(a->p.heap->bottom == b->p.heap->bottom);
}
static void compare(uint32_t indexed, uint32_t predicate, uint32_t count,
                    uint32_t vertices, uint32_t instances)
{
   uint32_t src[5] = {vertices, instances, 7, 11, 13};
   uint32_t old_stats[2] = {UINT32_MAX - 2, 4};
   uint32_t new_stats[2] = {UINT32_MAX - 2, 4};
   uint32_t pass[2] = {predicate, 0};
   struct poly_heap old_heap = {99}, new_heap = {99};
   struct panlib_tess_draw old = {
      .p.heap = &old_heap, .input_patch_size = 3, .max_patches = 5,
      .indexed = indexed,
   };
   struct panlib_tess_draw new = old;
   new.p.heap = &new_heap;

   panlib_tess_setup(&old, src, &count, 1);
   if (!predicate) {
      old.in_draw[0] = old.in_draw[1] = 0;
      old.patches_per_instance = old.instances = 0;
      old.total_patches = 0;
   }
   for (uint32_t iteration = 0; iteration < 4; iteration++) {
      if (iteration == 1) {
         old.idx_total = new.idx_total = 10;
         old.idx_cursor = new.idx_cursor = 4;
         src[0] = 0;
      } else if (iteration == 2) {
         old.idx_cursor = old.idx_total;
         new.idx_cursor = new.idx_total;
      }
      panlib_tess_step(&old, old_stats);
      panlib_tess_setup_step(&new, new_stats, src, &count, 1, pass);
      check_equal(&old, &new);
      assert(!memcmp(old_stats, new_stats, sizeof(old_stats)));
      assert(pass[1] == 1);
   }
}
int main(void)
{
   for (uint32_t indexed = 0; indexed < 2; indexed++)
      for (uint32_t predicate = 0; predicate < 2; predicate++)
         for (uint32_t count = 0; count <= 2; count += 2) {
            compare(indexed, predicate, count, 9, 5000);
            compare(indexed, predicate, count, 30, 2);
            compare(indexed, predicate, count, 0, 3);
         }
   return 0;
}
""")

    def test_fan_chunk_indices_keep_hub_and_window(self):
        helper = (MESA / "src/panfrost/libpan/draw_helper.cl").read_text()
        start = helper.index("KERNEL(64)\npanlib_fan_chunk_indices")
        end = helper.index("\n}\n", start) + 3
        run_c(r"""
#include <assert.h>
#include <stdint.h>
#define global
#define KERNEL(n) static void
static struct { uint32_t x; } cl_global_id;
""" + helper[start:end] + r"""
static void generate(uint32_t *dst, uint64_t src, uint32_t size,
                     uint32_t total, uint32_t hub, uint32_t first)
{
   for (cl_global_id.x = 0; cl_global_id.x < 5; cl_global_id.x++)
      panlib_fan_chunk_indices(dst, src, size, total, hub, first, 4);
}
int main(void)
{
   uint32_t out[] = {99, 99, 99, 99, 99};
   generate(out, 0, 0, 0, 0, 5);
   assert(out[0] == 0 && out[1] == 5 && out[2] == 6 && out[3] == 7);
   assert(out[4] == 99);

   uint16_t src16[] = {100, 200, 300, 400, 500, 600};
   generate(out, (uintptr_t)src16, 2, 6, 1, 3);
   assert(out[0] == 200 && out[1] == 400 && out[2] == 500 && out[3] == 600);
   generate(out, (uintptr_t)src16, 2, 6, 0, 4);
   assert(out[0] == 100 && out[1] == 500 && out[2] == 600 && out[3] == 0);

   uint32_t src32[] = {7, 8, 9, 10};
   generate(out, (uintptr_t)src32, 4, 4, 1, 2);
   assert(out[0] == 8 && out[1] == 9 && out[2] == 10 && out[3] == 0);
   uint8_t src8[] = {11, 12, 13, 14};
   generate(out, (uintptr_t)src8, 1, 4, 0, 1);
   assert(out[0] == 11 && out[1] == 12 && out[2] == 13 && out[3] == 14);
   return 0;
}
""")

    def test_gpu_fan_chunk_loop_preserves_primitives_and_instance_ranges(self):
        helper = (MESA / "src/panfrost/libpan/fan_chunks.cl").read_text()
        fan_header = (MESA / "src/panfrost/libpan/fan_chunks.h").read_text()
        header = (MESA / "src/panfrost/libpan/tess_draw.h").read_text()
        enums = (MESA / "src/compiler/shader_enums.h").read_text()
        primitive = re.search(
            r"enum ENUM_PACKED mesa_prim\s*\{.*?\};", enums, re.DOTALL)
        count = re.search(
            r"static inline unsigned\nu_decomposed_prims_for_vertices"
            r"\([^)]*\)\n\{.*?\n\}", enums, re.DOTALL)
        state = re.search(
            r"struct panlib_chunk_draw \{.*?\} PACKED;", header, re.DOTALL)
        fan_state = re.search(
            r"struct panlib_fan_chunk \{.*?\} PACKED;", fan_header, re.DOTALL)
        self.assertTrue(all((primitive, count, state, fan_state)))
        start = helper.index("#define FAN_WG")
        end = helper.index("/* An indirect fan lowered in one pass", start)
        kernels = helper[start:end].replace(
            "local uint32_t tmp[4 * FAN_WG];",
            "static uint32_t tmp[4 * FAN_WG];",
        )
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <pthread.h>
#define global
#define local
#define KERNEL(n) static void
#define PACKED __attribute__((packed))
#define ENUM_PACKED
#define PANLIB_CHUNK_MAX_INSTANCES 2048u
#define PANLIB_FAN_NO_HUB UINT32_MAX
#define atomic_uint uint32_t
#define atomic_fetch_add(p, v) __atomic_fetch_add((p), (v), __ATOMIC_RELAXED)
#define min(a, b) ((a) < (b) ? (a) : (b))
#define max(a, b) ((a) > (b) ? (a) : (b))
#define CLK_LOCAL_MEM_FENCE 1
#define CLK_GLOBAL_MEM_FENCE 2
#define debug_printf(...) ((void)0)
static pthread_barrier_t group_barrier;
static _Thread_local struct { uint32_t x; } cl_local_id, cl_global_id;
#define barrier(flags) do { \
   (void)(flags); \
   int ret = pthread_barrier_wait(&group_barrier); \
   if (ret != 0 && ret != PTHREAD_BARRIER_SERIAL_THREAD) abort(); \
} while (0)
""" + primitive.group() + "\n" + count.group() + "\n" + state.group()
              + "\n" + fan_state.group() + "\n" + kernels + r"""
struct launch_args {
   struct panlib_chunk_draw *c;
   struct panlib_fan_chunk *f;
   uint32_t id;
};
static void *launch_thread(void *ptr)
{
   struct launch_args *args = ptr;
   cl_local_id.x = args->id;
   panlib_fan_chunk_step(args->c, args->f);
   return NULL;
}
static void step(struct panlib_chunk_draw *c, struct panlib_fan_chunk *f)
{
   pthread_t threads[FAN_WG];
   struct launch_args args[FAN_WG];
   pthread_attr_t attr;
   if (pthread_barrier_init(&group_barrier, NULL, FAN_WG) ||
       pthread_attr_init(&attr) || pthread_attr_setstacksize(&attr, 65536))
      abort();
   for (uint32_t i = 0; i < FAN_WG; i++) {
      args[i] = (struct launch_args){c, f, i};
      if (pthread_create(&threads[i], &attr, launch_thread, &args[i]))
         abort();
   }
   for (uint32_t i = 0; i < FAN_WG; i++)
      if (pthread_join(threads[i], NULL))
         abort();
   pthread_attr_destroy(&attr);
   pthread_barrier_destroy(&group_barrier);
}
struct tri { uint32_t a, b, c; };
static unsigned triangles(const uint32_t *indices, unsigned count,
                          struct tri *out)
{
   uint32_t hub = 0, prev = 0;
   unsigned run = 0, n = 0;
   for (unsigned i = 0; i < count; i++) {
      if (indices[i] == UINT32_MAX) {
         run = 0;
      } else {
         if (run == 0) hub = indices[i];
         if (run >= 2) out[n++] = (struct tri){hub, prev, indices[i]};
         prev = indices[i];
         run++;
      }
   }
   return n;
}
static void check_windows(const uint32_t *reference, unsigned count,
                          const void *input, unsigned index_size, bool restart)
{
   struct tri expected[64], actual[64];
   const unsigned expected_count = triangles(reference, count, expected);
   uint32_t out[16], query = 0;
   struct panlib_chunk_draw c = {
      .index_buffer = (uintptr_t)input, .prims_generated = (uintptr_t)&query,
      .indexed = index_size != 0, .index_size = index_size,
      .index_count_el = count + 2, .restart = restart,
      .prim = MESA_PRIM_TRIANGLE_FAN, .max_verts = 6, .view_count = 2,
      .in_draw = { count, 2, index_size ? 2 : 11, 19, 27 },
   };
   if (!index_size) c.in_draw[3] = 27;
   struct panlib_fan_chunk f = {
      .indices = (uintptr_t)out, .hub = PANLIB_FAN_NO_HUB,
   };
   unsigned emitted[2] = {0, 0}, steps = 0;
   do {
      assert(++steps < 50);
      step(&c, &f);
      if (!f.c_count) continue;
      assert(c.draw[0] == f.c_count && c.draw[1] == 1);
      assert(c.chunk_instance < 2 && c.prim_base == emitted[c.chunk_instance]);
      assert(c.draw[2] == 0 && c.draw[3] == (index_size ? 19 : 11));
      assert(c.draw[4] == 27);
      for (cl_global_id.x = 0; cl_global_id.x < f.c_count; cl_global_id.x++)
         panlib_fan_chunk_fill(&c, &f);
      unsigned produced = triangles(out, f.c_count, actual);
      for (unsigned j = 0; j < produced; j++) {
         assert(emitted[c.chunk_instance] < expected_count);
         struct tri e = expected[emitted[c.chunk_instance]++];
         assert(actual[j].a == e.a && actual[j].b == e.b &&
                actual[j].c == e.c);
      }
   } while (c.more);
   assert(emitted[0] == expected_count && emitted[1] == expected_count);
   assert(query == expected_count * 2 * c.view_count);
}
int main(void)
{
   const uint32_t nonindexed[] = {0,1,2,3,4,5,6,7,8,9,10,11,12};
   check_windows(nonindexed, 13, NULL, 0, false);
   const uint32_t reference[] = {
      10,11,12,13,14,15,16,UINT32_MAX,20,21,22,23,24,25,
      UINT32_MAX,UINT32_MAX,30,31,32,33,34,
   };
   const uint8_t input8[] = {
      99,99,10,11,12,13,14,15,16,255,20,21,22,23,24,25,
      255,255,30,31,32,33,34,
   };
   const uint16_t input16[] = {
      99,99,10,11,12,13,14,15,16,UINT16_MAX,20,21,22,23,24,25,
      UINT16_MAX,UINT16_MAX,30,31,32,33,34,
   };
   const uint32_t input32[] = {
      99,99,10,11,12,13,14,15,16,UINT32_MAX,20,21,22,23,24,25,
      UINT32_MAX,UINT32_MAX,30,31,32,33,34,
   };
   check_windows(reference, 21, input8, 1, true);
   check_windows(reference, 21, input16, 2, true);
   check_windows(reference, 21, input32, 4, true);

   uint32_t out[4];
   struct panlib_chunk_draw c = {
      .prim = MESA_PRIM_TRIANGLE_FAN, .max_verts = 10000,
      .view_count = 1, .in_draw = {3, 5000, 11, 27},
   };
   struct panlib_fan_chunk f = {
      .indices = (uintptr_t)out, .hub = PANLIB_FAN_NO_HUB,
   };
   const uint32_t offsets[] = {0, 2048, 4096};
   const uint32_t sizes[] = {2048, 2048, 904};
   for (unsigned i = 0; i < 3; i++) {
      step(&c, &f);
      assert(c.draw[0] == 3 && c.draw[1] == sizes[i]);
      assert(c.chunk_instance == offsets[i] && c.draw[4] == 27);
      assert(c.more == (i != 2));
   }
   const uint32_t caps[] = {2, 3000};
   for (unsigned j = 0; j < 2; j++) {
      uint32_t instances = j ? 5000 : 5;
      uint32_t limit = j ? 2048 : 2;
      c = (struct panlib_chunk_draw){
         .prim = MESA_PRIM_TRIANGLE_FAN, .max_verts = 10000,
         .max_insts = caps[j], .view_count = 1, .in_draw = {3, instances, 11, 27},
      };
      f = (struct panlib_fan_chunk){
         .indices = (uintptr_t)out, .hub = PANLIB_FAN_NO_HUB,
      };
      for (uint32_t cursor = 0; cursor < instances;) {
         uint32_t count = min(limit, instances - cursor);
         step(&c, &f);
         assert(c.draw[1] == count && c.chunk_instance == cursor);
         cursor += count;
         assert(c.more == (cursor < instances));
      }
   }
   return 0;
}
""", cc_args=("-pthread",))

    def test_fragment_layout_uses_compiled_geometry_raster_variant(self):
        source = (MESA / "src/panfrost/vulkan/panvk_vX_shader.c").read_text()
        header = (MESA / "src/panfrost/vulkan/panvk_shader.h").read_text()
        start = source.index("/* The last geometry stage before the FS")
        end = source.index(
            "#if PAN_ARCH >= 10\n         if (prev_shader->vk.stage", start
        )
        selection = source[start:end]
        helper = re.search(
            r"(?:const static|static const) struct panvk_shader_variant \*\n"
            r"panvk_rast_gs_variant\([^)]*\)\n\{.*?\n\}",
            header, re.DOTALL,
        )
        self.assertIsNotNone(helper)
        for arch in (10, 11, 12):
            with self.subTest(arch=arch):
                run_c(r"""
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#define PAN_ARCH """ + str(arch) + r"""
enum { MESA_SHADER_VERTEX = 0, MESA_SHADER_TESS_EVAL = 2,
       MESA_SHADER_GEOMETRY = 3 };
enum { PANVK_GS_VARIANT_RAST = 0, PANVK_GS_VARIANT_PASSTHROUGH = 4 };
enum { PANVK_VS_VARIANT_GPU_PASSTHROUGH = 5 };
struct pan_varying_layout { int known, id; };
struct panvk_shader_variant {
   struct { int stage; struct { struct pan_varying_layout formats; } varyings; } info;
};
struct panvk_shader {
   struct { int stage; } vk;
   struct { unsigned vp_scissor_loc; } gpu_prerast;
   struct panvk_shader_variant variants[6];
};
#define panvk_shader_foreach_variant(shader, variant) \
   for (struct panvk_shader_variant *variant = (shader)->variants; \
        variant < (shader)->variants + 6; variant++)
#define panvk_shader_foreach_variant_const panvk_shader_foreach_variant
#define pan_varying_layout_require_layout(layout) assert((layout)->known)
""" + helper.group() + r"""
static const struct pan_varying_layout *
fragment_layout(struct panvk_shader *prev_shader)
{
   const struct pan_varying_layout *vs_varying_layout = NULL;
   uint8_t scissor_loc = 0;
""" + selection + r"""
   (void)scissor_loc;
   return vs_varying_layout;
}
int main(void)
{
   (void)panvk_rast_gs_variant;
   struct panvk_shader gs = { .vk.stage = MESA_SHADER_GEOMETRY };
   gs.variants[PAN_ARCH == 11 ? PANVK_GS_VARIANT_PASSTHROUGH :
                               PANVK_GS_VARIANT_RAST].info.varyings.formats =
      (struct pan_varying_layout){ .known = 1, .id = 42 };
   assert(fragment_layout(&gs)->id == 42);
   struct panvk_shader vs = { .vk.stage = MESA_SHADER_VERTEX };
   vs.variants[0].info.varyings.formats =
      (struct pan_varying_layout){ .known = 1, .id = 7 };
   assert(fragment_layout(&vs)->id == 7);
   vs.gpu_prerast.vp_scissor_loc = 3;
   vs.variants[PANVK_VS_VARIANT_GPU_PASSTHROUGH].info.varyings.formats =
      (struct pan_varying_layout){ .known = 1, .id = 8 };
   assert(fragment_layout(&vs)->id == 8);
   vs.vk.stage = MESA_SHADER_TESS_EVAL;
   assert(fragment_layout(&vs)->id == 8);
   return 0;
}
""")

    def test_geometry_viewport_changes_dirty_raster_push_uniforms(self):
        source = (MESA / "src/panfrost/vulkan/panvk_vX_cmd_draw.c").read_text()
        match = re.search(
            r"const struct panvk_shader \*pshader =\s*"
            r"panvk_prerast_viewport_shader\(&cmdbuf->state.gfx\);"
            r".*?\n      \}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match, "Missing geometry viewport uniform invalidation")
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
struct panvk_shader_variant { struct { unsigned used_sysvals; } fau; };
struct panvk_shader {
   bool has_viewport;
   struct panvk_shader_variant gs_raster, gpu_raster;
};
struct panvk_cmd_graphics_state {
   struct { struct panvk_shader *shader; } gs, tes, vs;
   bool vs_dirty;
};
struct cmdbuf { struct { struct panvk_cmd_graphics_state gfx; } state; };
enum { PANVK_VS_VARIANT_GPU_PASSTHROUGH };
#define VS_PUSH_UNIFORMS 0
#define BITSET_AND(dst, a, b) ((dst) = (a) & (b))
#define BITSET_IS_EMPTY(set) ((set) == 0)
#define gfx_state_set_dirty(cmd, bit) ((cmd)->state.gfx.vs_dirty = true)
static const struct panvk_shader *
panvk_prerast_viewport_shader(struct panvk_cmd_graphics_state *gfx)
{
   struct panvk_shader *shader =
      gfx->gs.shader ? gfx->gs.shader :
      gfx->tes.shader ? gfx->tes.shader : gfx->vs.shader;
   return shader && shader->has_viewport ? shader : 0;
}
static const struct panvk_shader_variant *
panvk_rast_gs_variant(const struct panvk_shader *shader)
{
   return &shader->gs_raster;
}
static const struct panvk_shader_variant *
panvk_shader_gpu_prerast_variant(const struct panvk_shader *shader, int variant)
{
   (void)variant;
   return &shader->gpu_raster;
}
static void invalidate(struct cmdbuf *cmdbuf, unsigned dirty_sysvals)
{
   unsigned dirty_shader_sysvals;
""" + match.group() + r"""
}
int main(void)
{
   struct panvk_shader gs = { .has_viewport = true,
                              .gs_raster.fau.used_sysvals = 4 };
   struct panvk_shader vs = { .has_viewport = true,
                              .gpu_raster.fau.used_sysvals = 8 };
   struct panvk_shader tes = { .has_viewport = true,
                               .gpu_raster.fau.used_sysvals = 16 };
   struct cmdbuf cmd = { .state.gfx.gs.shader = &gs };
   invalidate(&cmd, 4);
   assert(cmd.state.gfx.vs_dirty);
   cmd.state.gfx.vs_dirty = false;
   invalidate(&cmd, 2);
   assert(!cmd.state.gfx.vs_dirty);
   gs.has_viewport = false;
   invalidate(&cmd, 4);
   assert(!cmd.state.gfx.vs_dirty);
   cmd.state.gfx.gs.shader = NULL;
   cmd.state.gfx.vs.shader = &vs;
   invalidate(&cmd, 8);
   assert(cmd.state.gfx.vs_dirty);
   cmd.state.gfx.vs_dirty = false;
   cmd.state.gfx.tes.shader = &tes;
   invalidate(&cmd, 8);
   assert(!cmd.state.gfx.vs_dirty);
   invalidate(&cmd, 16);
   assert(cmd.state.gfx.vs_dirty);
   return 0;
}
""")

    def test_attachmentless_sample_change_splits_owned_render_context(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        match = re.search(
            r"bool reemit_render_ctx = false;.*?"
            r"if \(reemit_render_ctx \|\| !inherits_render_ctx\(cmdbuf\)\) "
            r"\{.*?\n   \}",
            source, re.DOTALL,
        )
        split = re.search(
            r"static VkResult\nsplit_render_ctx\([^)]*\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match, "Missing variable-sample render context split")
        self.assertIsNotNone(split, "Missing render context split implementation")
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
typedef int VkResult;
enum { VK_SUCCESS = 0, VK_ERROR = -1 };
enum { VK_COMMAND_BUFFER_LEVEL_PRIMARY, VK_COMMAND_BUFFER_LEVEL_SECONDARY };
enum { VK_RENDERING_RESUMING_BIT = 1 };
struct pan_fb_layout { uint32_t sample_count, tile_size_px, tile_rt_alloc_B; };
struct panvk_cmd_buffer {
   struct { int level; struct {
      struct { bool rasterizer_discard_enable; } rs;
      struct { uint32_t rasterization_samples; } ms;
   } dynamic_graphics_state; } vk;
   struct { struct {
      struct { int syncobj; } occlusion_query;
      struct {
         struct { struct pan_fb_layout layout; uint32_t nr_samples; } fb;
         struct { int last, chain; } oq;
         struct { uint64_t gpu; } fbds;
         uint64_t tiler;
         uint32_t flags, vmr_samples;
         bool bound_attachments, vmr_mixed;
      } render;
   } gfx; } state;
   bool fail_split;
   unsigned splits, emissions;
};
#define panvk_per_arch(name) name
static bool inherits_render_ctx(struct panvk_cmd_buffer *cmd)
{
   return cmd->vk.level == VK_COMMAND_BUFFER_LEVEL_SECONDARY ||
          (cmd->state.gfx.render.flags & VK_RENDERING_RESUMING_BIT);
}
static int wrap_prev_oq(struct panvk_cmd_buffer *cmd)
{ return cmd->fail_split ? VK_ERROR : VK_SUCCESS; }
static void flush_tiling(struct panvk_cmd_buffer *cmd) { (void)cmd; }
static void issue_fragment_jobs(struct panvk_cmd_buffer *cmd) { (void)cmd; }
static void handle_deferred_queries(struct panvk_cmd_buffer *cmd) { (void)cmd; }
static void cmd_pstats_flush_pending(struct panvk_cmd_buffer *cmd)
{ cmd->splits++; }
""" + split.group() + r"""
static int get_render_ctx(struct panvk_cmd_buffer *cmd)
{
   assert(!inherits_render_ctx(cmd));
   cmd->emissions++;
   return VK_SUCCESS;
}
static int prepare(struct panvk_cmd_buffer *cmdbuf)
{
   VkResult result;
""" + match.group() + r"""
   return VK_SUCCESS;
}
int main(void)
{
   struct panvk_cmd_buffer cmd = {
      .vk.dynamic_graphics_state.ms.rasterization_samples = 4,
      .state.gfx.render.fb.layout.sample_count = 1,
   };
   assert(prepare(&cmd) == VK_SUCCESS);
   assert(cmd.splits == 1 && cmd.emissions == 1);
   assert(cmd.state.gfx.render.fb.nr_samples == 4);
   cmd = (struct panvk_cmd_buffer){
      .vk.level = VK_COMMAND_BUFFER_LEVEL_SECONDARY,
      .vk.dynamic_graphics_state.ms.rasterization_samples = 4,
      .state.gfx.render.fb.layout.sample_count = 1,
   };
   assert(prepare(&cmd) == VK_SUCCESS);
   assert(cmd.splits == 0 && cmd.emissions == 0);
   cmd = (struct panvk_cmd_buffer){
      .vk.dynamic_graphics_state.ms.rasterization_samples = 4,
      .state.gfx.render.fb.layout.sample_count = 1,
      .state.gfx.render.oq.last = 1,
   };
   cmd.fail_split = true;
   assert(prepare(&cmd) == VK_ERROR);
   assert(cmd.splits == 0 && cmd.emissions == 0);
   assert(cmd.state.gfx.render.fb.layout.sample_count == 1);
   return 0;
}
""")

    def test_attachmentless_suspend_and_resume_rebuild_sample_context(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        suspend = re.search(
            r"\} else if \((!cmdbuf->state\.gfx\.render\.bound_attachments)\) "
            r"\{\s*(?:/\*.*?\*/\s*)?(result = split_render_ctx\(cmdbuf\);"
            r"\s*if \(result != VK_SUCCESS\)\s*return;)\s*\}",
            source, re.DOTALL,
        )
        resume = re.search(
            r"if \(!state->render\.bound_attachments\)\s*"
            r"state->render\.flags &= ~VK_RENDERING_RESUMING_BIT;",
            source,
        )
        split = re.search(
            r"static VkResult\nsplit_render_ctx\([^)]*\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        prepare = re.search(
            r"bool reemit_render_ctx = false;.*?"
            r"if \(reemit_render_ctx \|\| !inherits_render_ctx\(cmdbuf\)\) "
            r"\{.*?\n   \}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(
            suspend, "Suspended attachmentless pass must end its context",
        )
        self.assertIsNotNone(
            resume, "Attachmentless resume must use an owned context",
        )
        self.assertIsNotNone(split)
        self.assertIsNotNone(prepare)
        self.assertRegex(
            split.group(),
            r"cmdbuf->state\.gfx\.render\.flags\s*&=\s*"
            r"~VK_RENDERING_RESUMING_BIT;",
        )
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
typedef int VkResult;
enum { VK_SUCCESS = 0, VK_ERROR = -1 };
enum { VK_COMMAND_BUFFER_LEVEL_PRIMARY, VK_COMMAND_BUFFER_LEVEL_SECONDARY };
enum { VK_RENDERING_RESUMING_BIT = 1 };
struct pan_fb_layout { uint32_t sample_count, tile_size_px, tile_rt_alloc_B; };
struct panvk_cmd_buffer {
   struct { int level; struct {
      struct { bool rasterizer_discard_enable; } rs;
      struct { uint32_t rasterization_samples; } ms;
   } dynamic_graphics_state; } vk;
   struct { struct {
      struct { int syncobj; } occlusion_query;
      struct {
         struct { struct pan_fb_layout layout; uint32_t nr_samples; } fb;
         struct { int last, chain; } oq;
         struct { uint64_t gpu; } fbds;
         uint64_t tiler;
         uint32_t flags, vmr_samples;
         bool bound_attachments, vmr_mixed;
      } render;
   } gfx; } state;
   bool fail_split;
   unsigned splits, emissions;
};
#define panvk_per_arch(name) name
static bool inherits_render_ctx(struct panvk_cmd_buffer *cmd)
{
   return cmd->vk.level == VK_COMMAND_BUFFER_LEVEL_SECONDARY ||
          (cmd->state.gfx.render.flags & VK_RENDERING_RESUMING_BIT);
}
static int wrap_prev_oq(struct panvk_cmd_buffer *cmd)
{ return cmd->fail_split ? VK_ERROR : VK_SUCCESS; }
static void flush_tiling(struct panvk_cmd_buffer *cmd) { (void)cmd; }
static void issue_fragment_jobs(struct panvk_cmd_buffer *cmd) { (void)cmd; }
static void handle_deferred_queries(struct panvk_cmd_buffer *cmd) { (void)cmd; }
static void cmd_pstats_flush_pending(struct panvk_cmd_buffer *cmd)
{ cmd->splits++; }
""" + split.group() + r"""
static int get_render_ctx(struct panvk_cmd_buffer *cmd)
{
   assert(!inherits_render_ctx(cmd));
   cmd->emissions++;
   return VK_SUCCESS;
}
static void suspend_attachmentless(struct panvk_cmd_buffer *cmdbuf)
{
   VkResult result = VK_SUCCESS;
   bool suspending = true;
   if (!suspending) {
      (void)result;
   """ + suspend.group() + r"""
}
static void begin_rendering_resume(struct panvk_cmd_buffer *cmdbuf)
{
   """ + resume.group().replace(
      "state->render.", "cmdbuf->state.gfx.render."
   ) + r"""
}
static int prepare(struct panvk_cmd_buffer *cmdbuf)
{
   VkResult result;
""" + prepare.group() + r"""
   return VK_SUCCESS;
}
int main(void)
{
   struct panvk_cmd_buffer cmd = {
      .vk.dynamic_graphics_state.ms.rasterization_samples = 4,
      .state.gfx.render.fb.layout.sample_count = 1,
      .state.gfx.render.fbds.gpu = 1,
   };
   suspend_attachmentless(&cmd);
   assert(cmd.splits == 1 &&
          cmd.state.gfx.render.fb.layout.sample_count == 0);
   cmd.state.gfx.render.flags = VK_RENDERING_RESUMING_BIT;
   begin_rendering_resume(&cmd);
   assert(!inherits_render_ctx(&cmd));
   assert(prepare(&cmd) == VK_SUCCESS);
   assert(cmd.emissions == 1 && cmd.state.gfx.render.fb.nr_samples == 4);
   return 0;
}
""")

    def test_vmr_execution_stops_on_context_preparation_failure(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_buffer.c").read_text()
        start = source.index("      const struct panvk_vmr_segment *segs =")
        first_end = source.index(
            "\n\n      /* Write the conditional rendering", start,
        )
        loop = source.index("      for (uint32_t s = 0; s < seg_count; s++)", first_end)
        end = source.index(
            "      flush_sync_points(primary);\n\n      for (uint32_t j", loop,
        )
        run_c(r"""
#include <assert.h>
#include <stdint.h>
#include <stddef.h>
typedef int VkResult;
enum { VK_SUCCESS = 0, VK_ERROR = -1 };
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define panvk_per_arch(name) name
#define util_dynarray_num_elements(a, type) ((a)->count)
struct cs_index { uint64_t value; };
struct cs_builder { uint32_t req_resource_mask, calls; };
struct panvk_vmr_segment {
   uint32_t samples;
   uint64_t addr[2];
   uint32_t size[2], req_resource_mask[2];
};
struct panvk_cmd_buffer {
   struct { VkResult error; } vk;
   struct {
      struct cs_builder cs[2];
      struct { struct { uint32_t vmr_samples; } render; } gfx;
   } state;
   struct { struct panvk_vmr_segment *data; uint32_t count; } vmr_segs;
   uint32_t prepare_calls, fail_on, tail_calls, seen[4];
};
static VkResult cmd_prepare_exec_cmd_for_draws(struct panvk_cmd_buffer *p,
                                              struct panvk_cmd_buffer *s,
                                              uint32_t samples)
{
   (void)s;
   p->seen[p->prepare_calls] = samples;
   return ++p->prepare_calls == p->fail_on ? VK_ERROR : VK_SUCCESS;
}
#define vk_command_buffer_set_error(vk, err) ((vk)->error = (err))
static void flush_sync_points(struct panvk_cmd_buffer *p) { (void)p; }
static struct cs_builder *panvk_get_cs_builder(struct panvk_cmd_buffer *p,
                                                uint32_t i)
{ return &p->state.cs[i]; }
static struct cs_index cs_scratch_reg64(struct cs_builder *b, int n)
{ (void)b; return (struct cs_index){n}; }
static struct cs_index cs_scratch_reg32(struct cs_builder *b, int n)
{ (void)b; return (struct cs_index){n}; }
static void cs_move64_to(struct cs_builder *b, struct cs_index a, uint64_t n)
{ (void)b; (void)a; (void)n; }
static void cs_move32_to(struct cs_builder *b, struct cs_index a, uint32_t n)
{ (void)b; (void)a; (void)n; }
static void cs_call(struct cs_builder *b, struct cs_index a, struct cs_index n)
{ (void)a; (void)n; b->calls++; }
static void execute(struct panvk_cmd_buffer *primary,
                    struct panvk_cmd_buffer *secondary)
{
   do {
""" + source[start:first_end] + "\n" + source[loop:end] + r"""
      primary->tail_calls++;
   } while (0);
}
int main(void)
{
   struct panvk_vmr_segment segs[2] = {
      { .samples = 1, .size = {1, 0} },
      { .samples = 4, .size = {1, 0} },
   };
   struct panvk_cmd_buffer secondary = {
      .vmr_segs = {segs, 2}, .state.gfx.render.vmr_samples = 2,
   };
   for (uint32_t fail_on = 1; fail_on <= 3; fail_on++) {
      struct panvk_cmd_buffer primary = { .fail_on = fail_on };
      execute(&primary, &secondary);
      assert(primary.vk.error == VK_ERROR && primary.tail_calls == 0);
      assert(primary.state.cs[0].calls == fail_on - 1);
      assert(primary.prepare_calls == fail_on);
   }
   struct panvk_cmd_buffer primary = {0};
   execute(&primary, &secondary);
   assert(primary.vk.error == VK_SUCCESS && primary.tail_calls == 1);
   assert(primary.state.cs[0].calls == 2 && primary.prepare_calls == 3);
   assert(primary.seen[0] == 1 && primary.seen[1] == 4 && primary.seen[2] == 2);
   secondary.vmr_segs.count = 0;
   primary = (struct panvk_cmd_buffer){0};
   execute(&primary, &secondary);
   assert(primary.prepare_calls == 1 && primary.seen[0] == 2);
   assert(primary.tail_calls == 1 && primary.state.cs[0].calls == 0);
   return 0;
}
""")

    def test_vmr_primary_prepares_each_segment_context(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        match = re.search(
            r"VkResult\npanvk_per_arch\(cmd_prepare_exec_cmd_for_draws\)"
            r"\([^)]*\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match, "Missing secondary render-context preparation")
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
typedef int VkResult;
enum { VK_SUCCESS = 0, VK_ERROR = -1,
       VK_COMMAND_BUFFER_USAGE_RENDER_PASS_CONTINUE_BIT = 1 };
enum u_tristate { UNSET, FIRST };
struct pan_fb_layout { uint32_t sample_count; };
struct panvk_cmd_buffer {
   unsigned flags;
   struct { struct { struct {
      bool bound_attachments;
      struct { struct pan_fb_layout layout; uint32_t nr_samples; } fb;
      enum u_tristate first_provoking_vertex;
   } render; } gfx; } state;
   bool inherits, fail_split, fail_emit, fail_oq;
   unsigned splits, emissions, queries;
   enum u_tristate provoking;
};
#define panvk_per_arch(name) name
static bool inherits_render_ctx(struct panvk_cmd_buffer *p) { return p->inherits; }
static VkResult split_render_ctx(struct panvk_cmd_buffer *p)
{
   p->splits++;
   if (p->fail_split)
      return VK_ERROR;
   p->state.gfx.render.fb.layout.sample_count = 0;
   p->inherits = false;
   return VK_SUCCESS;
}
static void set_provoking_vertex_mode(struct panvk_cmd_buffer *p,
                                      enum u_tristate provoking)
{ p->provoking = provoking; }
static VkResult get_render_ctx(struct panvk_cmd_buffer *p)
{
   p->emissions++;
   if (p->fail_emit)
      return VK_ERROR;
   p->state.gfx.render.fb.layout.sample_count = p->state.gfx.render.fb.nr_samples;
   return VK_SUCCESS;
}
static VkResult prepare_oq(struct panvk_cmd_buffer *p)
{ p->queries++; return p->fail_oq ? VK_ERROR : VK_SUCCESS; }
""" + match.group() + r"""
int main(void)
{
   struct panvk_cmd_buffer primary = {0};
   struct panvk_cmd_buffer secondary = {
      .state.gfx.render.first_provoking_vertex = FIRST,
   };
   assert(cmd_prepare_exec_cmd_for_draws(&primary, &secondary, 1) == VK_SUCCESS);
   assert(primary.emissions == 0 && primary.queries == 0);
   secondary.flags = VK_COMMAND_BUFFER_USAGE_RENDER_PASS_CONTINUE_BIT;
   assert(cmd_prepare_exec_cmd_for_draws(&primary, &secondary, 1) == VK_SUCCESS);
   assert(primary.splits == 0 && primary.emissions == 1 && primary.queries == 1);
   assert(primary.state.gfx.render.fb.layout.sample_count == 1);
   assert(primary.provoking == FIRST);
   assert(cmd_prepare_exec_cmd_for_draws(&primary, &secondary, 4) == VK_SUCCESS);
   assert(primary.splits == 1 && primary.emissions == 2 && primary.queries == 2);
   assert(primary.state.gfx.render.fb.layout.sample_count == 4);

   primary = (struct panvk_cmd_buffer){ .inherits = true };
   primary.state.gfx.render.fb.layout.sample_count = 4;
   assert(cmd_prepare_exec_cmd_for_draws(&primary, &secondary, 4) == VK_SUCCESS);
   assert(primary.splits == 0 && primary.emissions == 0 && primary.queries == 1);
   assert(cmd_prepare_exec_cmd_for_draws(&primary, &secondary, 1) == VK_SUCCESS);
   assert(primary.splits == 1 && primary.emissions == 1 && !primary.inherits);

   primary = (struct panvk_cmd_buffer){0};
   primary.state.gfx.render.bound_attachments = true;
   primary.state.gfx.render.fb.layout.sample_count = 4;
   primary.state.gfx.render.fb.nr_samples = 4;
   assert(cmd_prepare_exec_cmd_for_draws(&primary, &secondary, 1) == VK_SUCCESS);
   assert(primary.splits == 0 && primary.state.gfx.render.fb.nr_samples == 4);
   primary.state.gfx.render.bound_attachments = false;
   assert(cmd_prepare_exec_cmd_for_draws(&primary, &secondary, 0) == VK_SUCCESS);
   assert(primary.splits == 0 && primary.state.gfx.render.fb.nr_samples == 4);

   primary = (struct panvk_cmd_buffer){ .fail_split = true };
   primary.state.gfx.render.fb.layout.sample_count = 1;
   primary.state.gfx.render.fb.nr_samples = 1;
   assert(cmd_prepare_exec_cmd_for_draws(&primary, &secondary, 4) == VK_ERROR);
   assert(primary.emissions == 0 && primary.queries == 0);
   assert(primary.state.gfx.render.fb.nr_samples == 1);
   primary = (struct panvk_cmd_buffer){ .fail_emit = true };
   assert(cmd_prepare_exec_cmd_for_draws(&primary, &secondary, 1) == VK_ERROR);
   assert(primary.queries == 0);
   primary = (struct panvk_cmd_buffer){ .fail_oq = true };
   assert(cmd_prepare_exec_cmd_for_draws(&primary, &secondary, 1) == VK_ERROR);
   assert(primary.queries == 1);
   return 0;
}
""")

    def test_vmr_secondary_segments_and_cut_failure(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        track = re.search(
            r"static void\nvmr_track_secondary\([^)]*\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        draw = re.search(
            r"if \(!draw\.gpu_prerast_generated && !draw\.pstats_counted\) "
            r"\{.*?\n   \}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(track, "Missing secondary sample tracking")
        self.assertIsNotNone(draw, "Missing per-draw sample tracking")
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
enum { PRIMARY, SECONDARY };
struct vk_dynamic_graphics_state {
   struct { bool rasterizer_discard_enable; } rs;
   struct { uint32_t rasterization_samples; } ms;
};
struct panvk_cmd_buffer {
   struct {
      int level, record_result;
      struct vk_dynamic_graphics_state dynamic_graphics_state;
   } vk;
   struct { struct { struct {
      uint8_t vmr_samples;
      bool bound_attachments;
   } render; } gfx; } state;
   bool inherits, fail_cut;
   unsigned cuts, pstats;
   uint8_t cut_samples[4];
};
struct panvk_draw_info { bool gpu_prerast_generated, pstats_counted; };
#define VK_COMMAND_BUFFER_LEVEL_SECONDARY SECONDARY
#define panvk_per_arch(name) name
#define vk_command_buffer_has_error(vk) ((vk)->record_result != 0)
static bool inherits_render_ctx(struct panvk_cmd_buffer *cmd)
{ return cmd->inherits; }
static void cmd_cut_vmr_segment(struct panvk_cmd_buffer *cmd)
{
   cmd->cut_samples[cmd->cuts++] = cmd->state.gfx.render.vmr_samples;
   if (cmd->fail_cut)
      cmd->vk.record_result = -1;
}
static void cmd_pstats_draw(struct panvk_cmd_buffer *cmd,
                            struct panvk_draw_info *draw)
{ (void)draw; cmd->pstats++; }
""" + track.group() + r"""
static bool record_draw(struct panvk_cmd_buffer *cmdbuf)
{
   struct panvk_draw_info draw = {0};
""" + draw.group().replace("return;", "return false;") + r"""
   return true;
}
int main(void)
{
   struct panvk_cmd_buffer cmd = { .vk.level = SECONDARY, .inherits = true };
   const unsigned samples[] = {1, 1, 4, 4, 1, 4};
   for (unsigned i = 0; i < sizeof(samples) / sizeof(samples[0]); i++) {
      cmd.vk.dynamic_graphics_state.ms.rasterization_samples = samples[i];
      assert(record_draw(&cmd));
   }
   assert(cmd.cuts == 3 && cmd.pstats == 6);
   assert(cmd.cut_samples[0] == 1 && cmd.cut_samples[1] == 4 &&
          cmd.cut_samples[2] == 1 && cmd.state.gfx.render.vmr_samples == 4);

   cmd.state.gfx.render.bound_attachments = true;
   cmd.vk.dynamic_graphics_state.ms.rasterization_samples = 2;
   assert(record_draw(&cmd) && cmd.cuts == 3);
   cmd.state.gfx.render.bound_attachments = false;
   cmd.vk.dynamic_graphics_state.rs.rasterizer_discard_enable = true;
   assert(record_draw(&cmd) && cmd.cuts == 3);
   cmd.vk.dynamic_graphics_state.rs.rasterizer_discard_enable = false;
   cmd.inherits = false;
   assert(record_draw(&cmd) && cmd.cuts == 3);
   cmd.inherits = true;
   cmd.vk.level = PRIMARY;
   assert(record_draw(&cmd) && cmd.cuts == 3);

   cmd = (struct panvk_cmd_buffer){
      .vk.level = SECONDARY, .inherits = true, .fail_cut = true,
      .vk.dynamic_graphics_state.ms.rasterization_samples = 4,
      .state.gfx.render.vmr_samples = 1,
   };
   assert(!record_draw(&cmd));
   assert(cmd.vk.record_result == -1 && cmd.cuts == 1 && cmd.pstats == 0);
   return 0;
}
""")

    def test_empty_geometry_shader_still_counts_generated_primitives(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        match = re.search(
            r"const bool gs_counts_prims = .*?;"
            r"\s*if \(draw\.prim != MESA_PRIM_PATCHES.*?\)\s*return;",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match, "Missing empty-GS query handling")
        block = match.group().replace("return;", "return true;")
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
enum { MESA_PRIM_PATCHES = 1 };
struct cmdbuf {
   struct { struct {
      struct { bool shader; } gs;
      struct { bool ptr; } prims_generated_query;
   } gfx; } state;
   bool xfb;
};
struct shader { bool spd; };
struct draw { int prim; bool gpu_prerast_generated; };
#define panvk_priv_mem_check_alloc(spd) (spd)
#define gpu_prerast_xfb_active(cmd) ((cmd)->xfb)
static bool skipped(struct cmdbuf *cmdbuf, struct shader *vs, struct draw draw)
{
""" + block + r"""
   return false;
}
int main(void)
{
   struct cmdbuf cmd = { .state.gfx.gs.shader = true,
                         .state.gfx.prims_generated_query.ptr = true };
   struct shader vs = {0};
   struct draw draw = {0};
   assert(!skipped(&cmd, &vs, draw));
   cmd.state.gfx.prims_generated_query.ptr = false;
   assert(skipped(&cmd, &vs, draw));
   cmd.xfb = true;
   assert(!skipped(&cmd, &vs, draw));
   draw.gpu_prerast_generated = true;
   assert(skipped(&cmd, &vs, draw));
   draw.prim = MESA_PRIM_PATCHES;
   assert(!skipped(&cmd, &vs, draw));
   return 0;
}
""")

    def test_prerast_arena_context_is_queue_local(self):
        queue = (MESA / "src/panfrost/vulkan/csf/panvk_queue.h").read_text()
        context = (MESA / "src/panfrost/vulkan/csf/panvk_cmd_buffer.h").read_text()
        self.assertIn("gpu_prerast_arenas[PANVK_GPU_PRERAST_ARENA_COUNT]", queue)
        self.assertIn("gpu_prerast_scratch", queue)
        self.assertIn("gpu_prerast_arenas[PANVK_GPU_PRERAST_ARENA_COUNT]", context)
        self.assertIn("gpu_prerast_scratch", context)

    def test_prerast_secondary_arena_requirements_reach_submit(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_buffer.c").read_text()
        execute = re.search(
            r"panvk_per_arch\(CmdExecuteCommands\)\(.*?\n\}\n",
            source, re.DOTALL,
        )
        self.assertIsNotNone(execute)
        self.assertIn("secondary->state.gpu_prerast_arena_mask", execute.group())
        self.assertIn("primary->state.gpu_prerast_arena_mask", execute.group())

    def test_prerast_arena_alloc_failure_prevents_submit(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_gpu_queue.c").read_text()
        submit = re.search(
            r"panvk_per_arch\(gpu_queue_submit\)\(.*?\n\}\n",
            source, re.DOTALL,
        )
        self.assertIsNotNone(submit)
        body = submit.group()
        prepare = body.find("panvk_queue_prepare_prerast_arenas(")
        build = body.find("panvk_queue_submit_init_cmdbufs(")
        ioctl = body.find("panvk_queue_submit_ioctl(")
        self.assertTrue(0 <= prepare < build < ioctl)
        self.assertRegex(body[prepare:build], r"if \(result != VK_SUCCESS\)\s+goto out;")

    def test_prerast_cs_resolves_queue_relative_addresses_at_execution(self):
        header = (MESA / "src/panfrost/vulkan/csf/panvk_cmd_buffer.h").read_text()
        draw = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        dispatch = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_dispatch.c").read_text()
        precomp = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_precomp.c").read_text()
        device = (MESA / "src/panfrost/vulkan/panvk_vX_device.c").read_text()
        ctx = re.search(
            r"panvk_cs_load_prerast_ctx\(.*?\n\}", header, re.DOTALL)
        self.assertIsNotNone(ctx)
        self.assertIn("cs_subqueue_ctx_reg(b)", ctx.group())
        for helper in ("panvk_cs_load_prerast_arena", "panvk_cs_load_prerast_scratch",
                       "panvk_cs_load_prerast_sync"):
            self.assertIn(helper, header)
        self.assertEqual((64081 - 1) << 48, 0xFA50000000000000)
        self.assertNotRegex(draw, r"#define\s+cs_move64_to\b")
        self.assertRegex(
            draw, r"panvk_cs_move_addr64\(b, cs_sr_reg64\(b, IDVS, INDEX_BUFFER\),"
                  r"\s*draw->index.buffer_dev_addr\)")
        self.assertRegex(
            draw, r"cs_move64_to\(b, cs_sr_reg64\(b, IDVS, SCISSOR_BOX\),"
                  r"\s*scissor\.opaque\[0\] \|")
        self.assertRegex(dispatch, r"panvk_cs_move_(?:fau_ptr|addr64)\(")
        self.assertRegex(precomp, r"panvk_cs_move_(?:fau_ptr|addr64)\(")
        for source in (draw, dispatch, precomp, device):
            self.assertNotIn("device_gpu_prerast_arena", source)
            self.assertNotIn("gpu_prerast_lock", source)
        self.assertNotRegex(draw, r"cs_store64\([^;]*,\s*(?:push|td|cd)\.gpu")

    def test_prerast_mutable_buffers_are_queue_private(self):
        draw = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        tess = draw[draw.index("static void\ngpu_prerast_tess("):
                    draw.index("static bool\ngpu_prerast_needed(")]
        chunk = draw[draw.index("static void\ngpu_prerast_chunk_loop("):
                     draw.index("static void\ngpu_prerast_draw_split(")]
        vp = draw[draw.index("static bool\ngpu_prerast_vp_prepare("):
                  draw.index("static void\ngpu_prerast_tess(")]
        self.assertNotIn("pass_mem.gpu", tess)
        self.assertRegex(tess, r"const uint64_t pass_mem =\s*"
                        r"panvk_cmd_prerast_scratch_alloc\(")
        self.assertLess(tess.index("gpu_prerast_acquire_arena("),
                        tess.index("const uint64_t pass_mem"))
        for field in ("cd.gpu", "fd.gpu", "fib.gpu"):
            self.assertNotRegex(chunk, rf"panlib_\w+\([^;]*{re.escape(field)}")
        self.assertIn("offsetof(struct panlib_fan_chunk, indices)", chunk)
        self.assertIn("panvk_cs_prerast_copy", chunk)
        self.assertNotIn("panvk_cmd_alloc_dev_mem", vp)
        self.assertIn("panvk_gpu_prerast_vp_layout(", vp)
        self.assertIn("PANVK_GPU_PRERAST_VP_OFFSET", vp)
        split = draw[draw.index("static bool\ngpu_prerast_split_fan("):
                     draw.index("/* Returns true if the draw was split")]
        self.assertNotIn("panvk_cmd_alloc_dev_mem", split)
        self.assertLess(split.index("gpu_prerast_acquire_arena("),
                        split.index("panlib_fan_chunk_indices("))

    def test_prerast_viewport_storage_is_bounded_without_expanding_gs(self):
        header = (MESA / "src/panfrost/vulkan/panvk_gpu_prerast.h").read_text()
        self.assertIn("PANVK_GPU_PRERAST_VP_OFFSET -", header)
        match = re.search(r"static inline bool\npanvk_gpu_prerast_vp_layout\("
                          r".*?\n\}", header, re.DOTALL)
        self.assertIsNotNone(match)
        constants = "\n".join(re.findall(
            r"^#define PANVK_GPU_PRERAST_(?:VP_OFFSET|ARENA_SIZE|SCRATCH_SIZE|"
            r"SCRATCH_COMPUTE_FAU_OFFSET|SCRATCH_VERTEX_FAU_OFFSET) .*",
            header, re.MULTILINE))
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#define ALIGN_POT(v,a) (((v) + (a) - 1) & ~((uint64_t)(a) - 1))
""" + constants + "\n" + match.group() + r"""
int main(void)
{
   uint64_t out;
   assert(PANVK_GPU_PRERAST_SCRATCH_SIZE == 1024 * 1024);
   assert(PANVK_GPU_PRERAST_SCRATCH_COMPUTE_FAU_OFFSET == 832 * 1024);
   assert(PANVK_GPU_PRERAST_SCRATCH_VERTEX_FAU_OFFSET == 896 * 1024);
   assert(65537 * 4 + 3 * 256 + 64 < PANVK_GPU_PRERAST_SCRATCH_COMPUTE_FAU_OFFSET);
   const uint64_t count = 3 * ((2ull << 20) - 2);
   assert(panvk_gpu_prerast_vp_layout(12 + count * 12, count * 4, &out));
   assert(out % 16 == 0 && out >= PANVK_GPU_PRERAST_VP_OFFSET);
   assert(out + count * 4 <= PANVK_GPU_PRERAST_ARENA_SIZE);
   assert(panvk_gpu_prerast_vp_layout(16, 96ull * 1024 * 1024 - 16, &out));
   assert(!panvk_gpu_prerast_vp_layout(16, 96ull * 1024 * 1024 - 15, &out));
   assert(!panvk_gpu_prerast_vp_layout(UINT64_MAX, 1, &out));
   assert(!panvk_gpu_prerast_vp_layout(1, UINT64_MAX, &out));
   return 0;
}
""")

    def test_prerast_precompiled_calls_have_address_metadata(self):
        draw = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        precomp = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_precomp.c").read_text()
        body = draw[draw.index("gpu_prerast_copy_tess_draw("):
                    draw.index("\npanvk_cmd_draw(")]
        helpers = {"1d", "dynamic_csf", "vp_run_bytes", "chunk_topology"}
        for call in set(re.findall(r"\bpanlib_(\w+)\(", body)) - helpers:
            name = call.removesuffix("_struct")
            if name == "vp_runs_launch":
                self.assertIn("SLOT(vp_runs_launch, field)", precomp)
            else:
                self.assertIn(f"SLOT({name},", precomp, call)

    def test_prerast_relative_address_tags_resolve_per_queue(self):
        header = (MESA / "src/panfrost/vulkan/csf/panvk_cmd_buffer.h").read_text()
        start = header.index("#define PANVK_PRERAST_REL_TAG")
        end = header.index("struct panvk_prerast_reloc {", start)
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#define BITFIELD64_BIT(b) (1ull << (b))
#define BITFIELD64_MASK(b) (BITFIELD64_BIT(b) - 1)
enum panvk_gpu_prerast_arena_id {
   PANVK_GPU_PRERAST_ARENA_DRAW, PANVK_GPU_PRERAST_ARENA_TESS,
   PANVK_GPU_PRERAST_ARENA_TESS2, PANVK_GPU_PRERAST_ARENA_COUNT,
};
struct cs_builder { int kind; int arena; uint64_t value; };
struct cs_index { int reg; };
static void cs_move64_to(struct cs_builder *b, struct cs_index dst, uint64_t v)
{ (void)dst; b->kind = 1; b->value = v; }
static void panvk_cs_load_prerast_arena(struct cs_builder *b, struct cs_index dst,
                                        enum panvk_gpu_prerast_arena_id a, uint64_t o)
{ (void)dst; b->kind = 2; b->arena = a; b->value = o; }
static void panvk_cs_load_prerast_scratch(struct cs_builder *b, struct cs_index dst,
                                          enum panvk_gpu_prerast_arena_id a, uint64_t o)
{ (void)dst; b->kind = 3; b->arena = a; b->value = o; }
""" + header[start:end] + r"""
int main(void)
{
   struct cs_builder b = {0};
   struct cs_index r = {0};
   const uint64_t va = 0x0000ffffffff1000ull;
   assert(!panvk_prerast_is_rel(va));
   assert(!panvk_prerast_is_rel(0));
   panvk_cs_move_addr64(&b, r, va);
   assert(b.kind == 1 && b.value == va);
   for (unsigned a = 0; a < PANVK_GPU_PRERAST_ARENA_COUNT; a++) {
      uint64_t t = panvk_prerast_rel(PANVK_PRERAST_REL_ARENA, a, 0x1234);
      assert(panvk_prerast_is_rel(t) && panvk_prerast_rel_arena(t) == a);
      assert((t & 0xffff000000000000ull) != 0);
      panvk_cs_move_addr64(&b, r, t);
      assert(b.kind == 2 && b.arena == (int)a && b.value == 0x1234);
      t = panvk_prerast_rel(PANVK_PRERAST_REL_SCRATCH, a, 64);
      panvk_cs_move_addr64(&b, r, t + 8);
      assert(b.kind == 3 && b.arena == (int)a && b.value == 72);
   }
   return 0;
}
""")

    def test_prerast_precomp_relocates_only_pointer_fields(self):
        header = (MESA / "src/panfrost/vulkan/csf/panvk_cmd_buffer.h").read_text()
        precomp = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_precomp.c").read_text()
        draw = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        vp = re.search(r"case PANLIB_VP_RUNS_LAUNCH:.*?(?=\n\s*case|\n\s*default)",
                       precomp, re.DOTALL)
        self.assertIsNotNone(vp)
        for field in ("in_indices", "records", "out_indices", "header", "counts"):
            self.assertIn(f"VP_SLOT({field})", vp.group())
        self.assertNotIn("outputs_written", vp.group())
        self.assertIn("TESS_RELOC(p.heap)", draw)
        self.assertNotIn("panvk_prerast_collect_relocs(ptr.cpu", draw)
        start = header.index("static inline uint32_t\npanvk_prerast_collect_relocs(")
        end = header.index("\n}", start) + 2
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define BITFIELD64_BIT(b) (1ull << (b))
struct panvk_prerast_reloc { uint32_t offset; uint64_t value; };
static bool panvk_prerast_is_rel(uint64_t v) { return v >> 50 == 0x3e94; }
""" + header[start:end] + r"""
int main(void)
{
   const uint64_t tag = 0xfa50000000000000ull;
   uint64_t args[] = {tag + 1, tag + 2, 0x1234, tag + 3};
   struct panvk_prerast_reloc relocs[4];
   uint32_t n = panvk_prerast_collect_relocs(
      args, sizeof(args), BITFIELD64_BIT(0) | BITFIELD64_BIT(2),
      relocs, 4);
   assert(n == 1 && relocs[0].offset == 0 && relocs[0].value == tag + 1);
   assert(panvk_prerast_collect_relocs(args, sizeof(args),
          BITFIELD64_BIT(0) | BITFIELD64_BIT(3), relocs, 1) == UINT32_MAX);
   assert(panvk_prerast_collect_relocs(args, sizeof(args),
          BITFIELD64_BIT(4), relocs, 4) == UINT32_MAX);
   return 0;
}
""")

    def test_prerast_fau_relocations_only_match_prerast_sysvals(self):
        header = (MESA / "src/panfrost/vulkan/csf/panvk_cmd_buffer.h").read_text()
        start = header.index("static inline uint64_t\npanvk_cmd_prerast_bind_fau(")
        end = header.index("\n}\n", start) + 3
        draw = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        fs = draw[draw.index("   if (fs &&", draw.index("\nprepare_push_uniforms(")):]
        fs = fs[:fs.index("\n   return VK_SUCCESS;")]
        run_c(r"""
#pragma GCC diagnostic ignored "-Wunused-function"
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#define MAX_SYSVAL_FAUS 16
#define FAU_WORD_SIZE 8
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define BITSET_COUNT(bits) __builtin_popcount(bits)
#define MIN2(a, b) ((a) < (b) ? (a) : (b))
#define BITSET_FOREACH_SET(w, bits, max) \
   for ((w) = 0; (w) < (max); (w)++) if ((bits) & (1u << (w)))
#define sysval_fau_start(type, name) SYS_##name
#define SYS_gpu_prerast_params 1
#define SYS_gpu_prerast_records 3
#define SYS_gpu_prerast_tess 5
#define VK_ERROR_OUT_OF_DEVICE_MEMORY -2
enum panvk_subqueue_id { COMPUTE };
enum panvk_prerast_scratch_area { FAU };
struct vk_cmd { int error; };
struct panvk_cmd_buffer { struct vk_cmd vk; };
struct panvk_shader_variant { struct { unsigned total_count, used_sysvals; } fau; };
struct pan_ptr { void *cpu; uint64_t gpu; };
struct panvk_prerast_reloc { uint32_t offset; uint64_t value; };
struct cs_builder { int unused; };
static struct cs_builder builder;
static unsigned copies, reloc_count;
static struct panvk_prerast_reloc observed[32];
static bool panvk_prerast_is_rel(uint64_t v) { return (v >> 50) == 0x3e94; }
static void vk_command_buffer_set_error(struct vk_cmd *v, int e) { v->error = e; }
static uint64_t panvk_cmd_prerast_scratch_alloc(struct panvk_cmd_buffer *c,
                                                 int a, uint32_t n)
{ (void)c; (void)a; (void)n; return 0x1234; }
static struct cs_builder *panvk_get_cs_builder(struct panvk_cmd_buffer *c, int s)
{ (void)c; (void)s; return &builder; }
static void panvk_cs_prerast_copy(struct cs_builder *b, uint64_t d, uint64_t s,
                                  uint32_t n, const struct panvk_prerast_reloc *r,
                                  unsigned count)
{
   (void)b; (void)d; (void)s; (void)n;
   copies++; reloc_count = count;
   for (unsigned i = 0; i < count; i++) observed[i] = r[i];
}
""" + header[start:end] + r"""
int main(void)
{
   const uint64_t tag = (uint64_t)0x3e94 << 50;
   struct panvk_cmd_buffer c = {0};
   struct panvk_shader_variant sh = { .fau = {3, (1u << 0) | (1u << 1) | (1u << 3)} };
   uint64_t faus[6] = {tag | 42, tag | 100, 0x2000, tag | 43, tag | 101, tag | 102};
   struct pan_ptr push = {faus, 0x4000};
   assert(panvk_cmd_prerast_bind_fau(&c, COMPUTE, FAU, &sh, push, 2) == 0x1234);
   assert(copies == 1 && reloc_count == 3);
   assert(observed[0].offset == 8 && observed[0].value == (tag | 100));
   assert(observed[1].offset == 32 && observed[1].value == (tag | 101));
   assert(observed[2].offset == 40 && observed[2].value == (tag | 102));
   sh.fau.used_sysvals = 1u << 0;
   sh.fau.total_count = 1;
   assert(panvk_cmd_prerast_bind_fau(&c, COMPUTE, FAU, &sh, push, 1) == push.gpu);
   assert(copies == 1);
   uint64_t many[33];
   for (unsigned i = 0; i < 33; i++) many[i] = tag | i;
   sh.fau.used_sysvals = 1u << SYS_gpu_prerast_params;
   push.cpu = many;
   assert(panvk_cmd_prerast_bind_fau(&c, COMPUTE, FAU, &sh, push, 33) == 0);
   assert(c.vk.error == VK_ERROR_OUT_OF_DEVICE_MEMORY && copies == 1);
   return 0;
}
""")
        self.assertNotIn("panvk_cmd_prerast_bind_fau(", fs)
        self.assertIn("cmdbuf->state.gfx.fs.push_uniforms = push_uniforms.gpu;", fs)
        for name in ("params", "records", "tess"):
            self.assertIn(f"shader_uses_sysval(fs, graphics, gpu_prerast_{name})", fs)
        self.assertIn("vk_command_buffer_set_error(&cmdbuf->vk, VK_ERROR_UNKNOWN)", fs)

    def test_prerast_scratch_reuse_invalidates_after_each_copy(self):
        # GPU-side tessellation/chunk loops execute the same recorded scratch
        # copy repeatedly within one ownership window.
        header = (MESA / "src/panfrost/vulkan/csf/panvk_cmd_buffer.h").read_text()
        draw = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        start = header.index("static inline void\npanvk_cs_prerast_copy(")
        end = header.index("\n}\n", start) + 3
        for loop_start in ("gpu_prerast_tess(", "gpu_prerast_chunk_loop("):
            body = draw[draw.rindex("\n" + loop_start):]
            body = body[body.index("cs_while(b, MALI_CS_CONDITION_ALWAYS"):]
            self.assertIn("gpu_prerast_vs(cmdbuf", body[:body.index("cs_loop_conditional_break")])
        run_c(r"""
#pragma GCC diagnostic ignored "-Wunused-function"
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define BITFIELD_MASK(b) ((1u << (b)) - 1)
#define MIN2(a, b) ((a) < (b) ? (a) : (b))
#define PANVK_PRERAST_COPY_REG 12
#define SB_IMM_MASK 0
#define SB_ID(nm) 7
enum { MALI_CS_FLUSH_MODE_NONE, MALI_CS_FLUSH_MODE_CLEAN };
enum { MALI_CS_OTHER_FLUSH_MODE_NONE, MALI_CS_OTHER_FLUSH_MODE_INVALIDATE };
struct cs_builder { char log[256]; };
struct cs_index { int reg; };
struct cs_async_op { int sb; };
struct panvk_prerast_reloc { uint32_t offset; uint64_t value; };
static bool panvk_prerast_is_rel(uint64_t v) { return v >> 50; }
static struct cs_index cs_scratch_reg64(struct cs_builder *b, int r)
{ (void)b; return (struct cs_index){r}; }
static struct cs_index cs_scratch_reg32(struct cs_builder *b, int r)
{ (void)b; return (struct cs_index){r}; }
static struct cs_index cs_scratch_reg_tuple(struct cs_builder *b, int r, int n)
{ (void)b; (void)n; return (struct cs_index){r}; }
static void op(struct cs_builder *b, const char *s) { strcat(b->log, s); }
static void cs_move64_to(struct cs_builder *b, struct cs_index d, uint64_t v)
{ (void)d; (void)v; op(b, "m"); }
static void cs_move32_to(struct cs_builder *b, struct cs_index d, uint32_t v)
{ (void)d; (void)v; op(b, "m"); }
static void panvk_cs_move_addr64(struct cs_builder *b, struct cs_index d, uint64_t v)
{ (void)d; (void)v; op(b, "a"); }
static void cs_load_to(struct cs_builder *b, struct cs_index d, struct cs_index s,
                       unsigned m, int o)
{ (void)d; (void)s; (void)m; (void)o; op(b, "l"); }
static void cs_store(struct cs_builder *b, struct cs_index d, struct cs_index s,
                     unsigned m, int o)
{ (void)d; (void)s; (void)m; (void)o; op(b, "s"); }
static void cs_store64(struct cs_builder *b, struct cs_index d, struct cs_index s,
                       int o)
{ (void)d; (void)s; (void)o; op(b, "s"); }
static void cs_flush_stores(struct cs_builder *b) { op(b, "F"); }
static struct cs_async_op cs_defer(int mask, int sb)
{ (void)mask; return (struct cs_async_op){sb}; }
static void cs_flush_caches(struct cs_builder *b, int l2, int lsc, int other,
                            struct cs_index id, struct cs_async_op a)
{ (void)id; (void)a; op(b, other == MALI_CS_OTHER_FLUSH_MODE_INVALIDATE &&
                          l2 == MALI_CS_FLUSH_MODE_NONE &&
                          lsc == MALI_CS_FLUSH_MODE_NONE ? "I" : "X"); }
static void cs_wait_slot(struct cs_builder *b, int sb)
{ (void)sb; op(b, "W"); }
""" + header[start:end] + r"""
int main(void)
{
   struct cs_builder b = {0};
   const struct panvk_prerast_reloc r = {8, 1ull << 62};
   panvk_cs_prerast_copy(&b, 1ull << 62, 0x1000, 16, &r, 1);
   const char *tail = strrchr(b.log, 's');
   assert(tail && strcmp(tail + 1, "FmIW") == 0);
   memset(&b, 0, sizeof(b));
   panvk_cs_prerast_copy(&b, 1ull << 62, 0x1000, 16, &r, 1);
   tail = strrchr(b.log, 's');
   assert(tail && strcmp(tail + 1, "FmIW") == 0);
   return 0;
}
""")

    def test_prerast_arena_ownership_is_queue_local_without_submit_serialization(self):
        draw = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        queue = (MESA / "src/panfrost/vulkan/csf/panvk_vX_gpu_queue.c").read_text()
        sync = re.search(r"\ngpu_prerast_arena_sync\(.*?\n\}", draw, re.DOTALL)
        acquire = re.search(r"\ngpu_prerast_acquire_arena\(.*?\n\}", draw, re.DOTALL)
        release = re.search(r"\ngpu_prerast_release_arena\(.*?\n\}", draw, re.DOTALL)
        self.assertIsNotNone(sync)
        self.assertIsNotNone(acquire)
        self.assertIsNotNone(release)
        self.assertIn("panvk_cs_load_prerast_sync(", sync.group())
        self.assertIn("PANVK_SUBQUEUE_COMPUTE", acquire.group())
        self.assertRegex(acquire.group(),
                         r"cs_sync32_wait\(b, false, MALI_CS_CONDITION_GREATER")
        self.assertIn("PANVK_SUBQUEUE_VERTEX_TILER", release.group())
        self.assertRegex(release.group(),
                         r"cs_wait_slots\(b, dev->csf\.sb\.all_iters_mask\);"
                         r"\s*gpu_prerast_arena_sync")
        self.assertNotIn("kbase_prerast_arena_begin", queue)
        self.assertNotIn("gpu_prerast_lock", queue)
        self.assertRegex(queue, r"\.seqno = 1")
        self.assertIn("PANVK_QUEUE_PRERAST_SYNC_OFFSET", queue)

    def test_tessellation_arenas_alternate_between_tess_and_tess2(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        start = source.index("   const bool slot2 =", source.index("\ngpu_prerast_tess("))
        end = source.index("   const uint32_t ready_sync =", start)
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
enum panvk_gpu_prerast_arena_id {
   PANVK_GPU_PRERAST_ARENA_DRAW, PANVK_GPU_PRERAST_ARENA_TESS,
   PANVK_GPU_PRERAST_ARENA_TESS2,
};
struct panvk_device { struct { unsigned arenas; } tess_opt; };
struct panvk_cmd_buffer { struct { unsigned tess_draws; } state; };
static uint64_t gpu_prerast_use_arena(struct panvk_cmd_buffer *cmd,
                                      enum panvk_gpu_prerast_arena_id id)
{ (void)cmd; return id; }
static uint64_t select_arena(struct panvk_device *dev,
                             struct panvk_cmd_buffer *cmdbuf)
{
""" + source[start:end] + r"""
   assert(slot2 == (arena == PANVK_GPU_PRERAST_ARENA_TESS2));
   return arena;
}
int main(void)
{
   struct panvk_device dev = { .tess_opt.arenas = 1 };
   struct panvk_cmd_buffer cmd = {0};
   assert(select_arena(&dev, &cmd) == PANVK_GPU_PRERAST_ARENA_TESS);
   assert(select_arena(&dev, &cmd) == PANVK_GPU_PRERAST_ARENA_TESS);
   dev.tess_opt.arenas = 2;
   cmd.state.tess_draws = 0;
   assert(select_arena(&dev, &cmd) == PANVK_GPU_PRERAST_ARENA_TESS);
   assert(select_arena(&dev, &cmd) == PANVK_GPU_PRERAST_ARENA_TESS2);
   assert(select_arena(&dev, &cmd) == PANVK_GPU_PRERAST_ARENA_TESS);
   return 0;
}
""")

    def test_second_tessellation_arena_oom_fallback_is_sticky_per_queue(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_gpu_queue.c").read_text()
        match = re.search(
            r"static VkResult\npanvk_queue_prepare_prerast_arenas\(.*?\n\}\n",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        context = (MESA / "src/panfrost/vulkan/csf/panvk_cmd_buffer.h").read_text()
        # The GPU writes cond_render_flag in the context; host-published
        # arena fields must not share its cache line.
        self.assertRegex(
            context,
            r"uint32_t cond_render_flag;(?:\s*/\*(?:[^*]|\*(?!/))*\*/)?"
            r"\s*uint64_t gpu_prerast_arenas"
            r"\[PANVK_GPU_PRERAST_ARENA_COUNT\]\s*__attribute__\(\(aligned\(64\)\)\);",
        )
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#define HAVE_PAN_KMOD_KBASE 1
#define BITFIELD_BIT(b) (1u << (b))
#define container_of(p, t, m) ((t *)((char *)(p) - offsetof(t, m)))
#define p_atomic_add(p, v) (*(p) += (v))
typedef int VkResult;
enum { VK_SUCCESS = 0, VK_ERROR_OUT_OF_DEVICE_MEMORY = -2 };
enum panvk_gpu_prerast_arena_id {
   PANVK_GPU_PRERAST_ARENA_DRAW, PANVK_GPU_PRERAST_ARENA_TESS,
   PANVK_GPU_PRERAST_ARENA_TESS2, PANVK_GPU_PRERAST_ARENA_COUNT,
};
enum { PANVK_SUBQUEUE_COUNT = 3, PANVK_GPU_PRERAST_SCRATCH_SIZE = 16,
       PANVK_QUEUE_PRERAST_SYNC_OFFSET = 1000,
       PANVK_QUEUE_PRERAST_SYNC_STRIDE = 16 };
struct panvk_priv_mem { uint64_t addr; };
struct panvk_cs_subqueue_context {
   uint64_t other;
   uint64_t gpu_prerast_arenas[PANVK_GPU_PRERAST_ARENA_COUNT];
   uint64_t gpu_prerast_scratch[PANVK_GPU_PRERAST_ARENA_COUNT];
   uint64_t gpu_prerast_syncs[PANVK_GPU_PRERAST_ARENA_COUNT];
};
struct panvk_device { uint64_t gpu_prerast_allocated_B; unsigned fail, allocs; };
struct vk_device { struct panvk_device *dev; };
struct vk_command_buffer { int unused; };
struct panvk_cmd_buffer {
   struct vk_command_buffer vk;
   struct { uint32_t gpu_prerast_arena_mask; } state;
};
struct vk_queue_submit {
   uint32_t command_buffer_count;
   struct vk_command_buffer **command_buffers;
};
struct panvk_gpu_queue {
   struct { struct { struct vk_device *device; } base; } vk;
   struct { struct panvk_priv_mem context; } subqueues[PANVK_SUBQUEUE_COUNT];
   struct panvk_priv_mem syncobjs;
   struct panvk_priv_mem gpu_prerast_arenas[PANVK_GPU_PRERAST_ARENA_COUNT];
   struct panvk_priv_mem gpu_prerast_scratch[PANVK_GPU_PRERAST_ARENA_COUNT];
   uint64_t gpu_prerast_allocated_B;
   bool gpu_prerast_tess2_failed;
};
static struct panvk_cs_subqueue_context ctxs[PANVK_SUBQUEUE_COUNT];
#define to_panvk_device(d) ((d)->dev)
#define panvk_priv_mem_check_alloc(m) ((m).addr != 0)
#define panvk_priv_mem_dev_addr(m) ((m).addr)
#define panvk_priv_mem_host_addr(m) ((void *)&ctxs[(m).addr])
static uint64_t gpu_prerast_arena_size(enum panvk_gpu_prerast_arena_id a)
{ return a == PANVK_GPU_PRERAST_ARENA_DRAW ? 100 : 200; }
static unsigned cleans;
#define gpu_queue_uses_kbase(dev) ((void)(dev), true)
static void kbase_clean_priv_mem(struct panvk_priv_mem mem, size_t offset, size_t size)
{
   (void)mem;
   assert(offset == offsetof(struct panvk_cs_subqueue_context, gpu_prerast_arenas));
   assert(size == 3 * sizeof(uint64_t[PANVK_GPU_PRERAST_ARENA_COUNT]));
   cleans++;
}
static uint64_t next_va = 0x10000;
static unsigned freed;
static __attribute__((unused)) void panvk_pool_free_mem(struct panvk_priv_mem *mem)
{ assert(mem->addr); mem->addr = 0; freed++; }
static VkResult alloc_gpu_prerast_mem(struct panvk_device *dev, uint64_t size,
                                      const char *label, struct panvk_priv_mem *mem)
{
   (void)size; (void)label;
   if (dev->fail & BITFIELD_BIT(dev->allocs++))
      return VK_ERROR_OUT_OF_DEVICE_MEMORY;
   mem->addr = next_va;
   next_va += 0x10000;
   return VK_SUCCESS;
}
""" + match.group() + r"""
int main(void)
{
   struct panvk_device dev = {0};
   struct vk_device vkdev = { &dev };
   struct panvk_gpu_queue q = { .vk.base.device = &vkdev,
      .syncobjs.addr = 0x5000 };
   for (unsigned i = 0; i < PANVK_SUBQUEUE_COUNT; i++)
      q.subqueues[i].context.addr = i;
   struct panvk_cmd_buffer cmd = {0};
   struct vk_command_buffer *cmds[] = { &cmd.vk };
   struct vk_queue_submit s = { 1, cmds };

   cmd.state.gpu_prerast_arena_mask = 0;
   assert(panvk_queue_prepare_prerast_arenas(&q, &s) == VK_SUCCESS);
   assert(dev.allocs == 0);

   /* TESS arena, then TESS2 arena allocation fails: TESS2 falls back. */
   cmd.state.gpu_prerast_arena_mask = BITFIELD_BIT(PANVK_GPU_PRERAST_ARENA_TESS) |
                                      BITFIELD_BIT(PANVK_GPU_PRERAST_ARENA_TESS2);
   dev.fail = BITFIELD_BIT(2);
   assert(panvk_queue_prepare_prerast_arenas(&q, &s) == VK_SUCCESS);
   assert(q.gpu_prerast_tess2_failed);
   assert(dev.gpu_prerast_allocated_B == 200 + PANVK_GPU_PRERAST_SCRATCH_SIZE);
   assert(q.gpu_prerast_allocated_B == dev.gpu_prerast_allocated_B);
   for (unsigned i = 0; i < PANVK_SUBQUEUE_COUNT; i++) {
      const struct panvk_cs_subqueue_context *c = &ctxs[i];
      assert(c->gpu_prerast_arenas[PANVK_GPU_PRERAST_ARENA_TESS] != 0);
      assert(c->gpu_prerast_arenas[PANVK_GPU_PRERAST_ARENA_TESS2] ==
             c->gpu_prerast_arenas[PANVK_GPU_PRERAST_ARENA_TESS]);
      assert(c->gpu_prerast_scratch[PANVK_GPU_PRERAST_ARENA_TESS2] ==
             c->gpu_prerast_scratch[PANVK_GPU_PRERAST_ARENA_TESS]);
      assert(c->gpu_prerast_syncs[PANVK_GPU_PRERAST_ARENA_TESS2] ==
             c->gpu_prerast_syncs[PANVK_GPU_PRERAST_ARENA_TESS]);
      assert(c->gpu_prerast_syncs[PANVK_GPU_PRERAST_ARENA_TESS] ==
             0x5000 + PANVK_QUEUE_PRERAST_SYNC_OFFSET +
             PANVK_GPU_PRERAST_ARENA_TESS * PANVK_QUEUE_PRERAST_SYNC_STRIDE);
      assert(c->other == 0);
   }

   assert(cleans == PANVK_SUBQUEUE_COUNT);

   /* Sticky: later submits neither retry TESS2 nor allocate again, and
    * unchanged values are not re-published while earlier work may run. */
   unsigned allocs = dev.allocs;
   dev.fail = 0;
   for (unsigned i = 0; i < PANVK_SUBQUEUE_COUNT; i++)
      ctxs[i].other = 0x77;
   assert(panvk_queue_prepare_prerast_arenas(&q, &s) == VK_SUCCESS);
   assert(dev.allocs == allocs);
   assert(cleans == PANVK_SUBQUEUE_COUNT);

   /* A required arena failing is reported before any publication. */
   cmd.state.gpu_prerast_arena_mask = BITFIELD_BIT(PANVK_GPU_PRERAST_ARENA_DRAW);
   dev.fail = BITFIELD_BIT(dev.allocs);
   assert(panvk_queue_prepare_prerast_arenas(&q, &s) ==
          VK_ERROR_OUT_OF_DEVICE_MEMORY);
   assert(ctxs[0].gpu_prerast_arenas[PANVK_GPU_PRERAST_ARENA_DRAW] == 0);
   dev.fail = 0;
   assert(panvk_queue_prepare_prerast_arenas(&q, &s) == VK_SUCCESS);
   assert(ctxs[0].gpu_prerast_arenas[PANVK_GPU_PRERAST_ARENA_DRAW] != 0);
   assert(cleans == 2 * PANVK_SUBQUEUE_COUNT);
   assert(ctxs[0].other == 0x77);
   assert(dev.gpu_prerast_allocated_B ==
          300 + 2 * PANVK_GPU_PRERAST_SCRATCH_SIZE);

   /* If TESS2 scratch fails after its arena was allocated, release that
    * unused arena and remove it from both memory counters. */
   struct panvk_device dev2 = { .fail = BITFIELD_BIT(3) };
   struct vk_device vkdev2 = { &dev2 };
   struct panvk_gpu_queue q2 = { .vk.base.device = &vkdev2,
      .syncobjs.addr = 0x6000 };
   for (unsigned i = 0; i < PANVK_SUBQUEUE_COUNT; i++)
      q2.subqueues[i].context.addr = i;
   cmd.state.gpu_prerast_arena_mask = BITFIELD_BIT(PANVK_GPU_PRERAST_ARENA_TESS) |
                                      BITFIELD_BIT(PANVK_GPU_PRERAST_ARENA_TESS2);
   assert(panvk_queue_prepare_prerast_arenas(&q2, &s) == VK_SUCCESS);
   assert(q2.gpu_prerast_tess2_failed && freed == 1);
   assert(!q2.gpu_prerast_arenas[PANVK_GPU_PRERAST_ARENA_TESS2].addr);
   assert(dev2.gpu_prerast_allocated_B == 200 + PANVK_GPU_PRERAST_SCRATCH_SIZE);
   assert(q2.gpu_prerast_allocated_B == dev2.gpu_prerast_allocated_B);
   assert(ctxs[0].gpu_prerast_arenas[PANVK_GPU_PRERAST_ARENA_TESS2] ==
          ctxs[0].gpu_prerast_arenas[PANVK_GPU_PRERAST_ARENA_TESS]);
   return 0;
}
""")

    def test_prerast_dependencies_exist_before_lazy_arena_allocation(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_buffer.c").read_text()
        call = re.search(
            r"add_execution_dependency\(\s*dev,\s*wait_masks,\s*src\.stages,"
            r"\s*dst\.stages,\s*(.*?)\s*\);",
            source, re.DOTALL,
        )
        self.assertIsNotNone(call)
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
struct panvk_device {
   bool gpu_prerast_arena, gpu_prerast_tess_arena;
   bool gpu_prerast_wanted, gpu_prerast_tess_wanted;
};
#define panvk_priv_mem_check_alloc(mem) (mem)
static bool uses_prerast(struct panvk_device *dev)
{
   return """ + call.group(1) + r""";
}
int main(void)
{
   struct panvk_device dev = {0};
   assert(!uses_prerast(&dev));
   dev.gpu_prerast_wanted = true;
   assert(uses_prerast(&dev));
   dev.gpu_prerast_wanted = false;
   dev.gpu_prerast_tess_wanted = true;
   assert(uses_prerast(&dev));
   return 0;
}
""")

    def test_tessellation_only_device_orders_vertex_inputs_on_compute(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_cmd_buffer.h").read_text()
        start = source.index("static VkPipelineStageFlags2\npanvk_get_subqueue_stages(")
        end = source.index("\n}\n", start) + 3
        function = source[start:end]
        stages = sorted(set(re.findall(r"VK_PIPELINE_STAGE_2_\w+", function)))
        declarations = "\n".join(
            f"#define {stage} (1ull << {i})"
            for i, stage in enumerate(stages)
        )
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
typedef uint64_t VkPipelineStageFlags2;
enum panvk_subqueue_id {
   PANVK_SUBQUEUE_VERTEX_TILER,
   PANVK_SUBQUEUE_FRAGMENT,
   PANVK_SUBQUEUE_COMPUTE,
};
struct panvk_device {
   struct {
      struct { bool geometryShader, tessellationShader; } enabled_features;
   } vk;
};
#define UNREACHABLE(reason) __builtin_unreachable()
""" + declarations + "\n" + function + r"""
int main(void)
{
   struct panvk_device dev = {
      .vk.enabled_features.tessellationShader = true,
   };
   VkPipelineStageFlags2 compute =
      panvk_get_subqueue_stages(&dev, PANVK_SUBQUEUE_COMPUTE);
   assert(compute & VK_PIPELINE_STAGE_2_VERTEX_SHADER_BIT);
   assert(compute & VK_PIPELINE_STAGE_2_VERTEX_ATTRIBUTE_INPUT_BIT);
   dev.vk.enabled_features.tessellationShader = false;
   compute = panvk_get_subqueue_stages(&dev, PANVK_SUBQUEUE_COMPUTE);
   assert(!(compute & VK_PIPELINE_STAGE_2_VERTEX_SHADER_BIT));
   return 0;
}
""")

    def test_g615_raster_variant_preserves_downstream_gs(self):
        source = (MESA / "src/panfrost/vulkan/panvk_shader.h").read_text()
        match = re.search(
            r"(?:const static|static const) struct panvk_shader_variant \*\n"
            r"panvk_rast_gs_variant\([^)]*\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        for arch in (10, 11, 12):
            with self.subTest(arch=arch):
                run_c(r"""
#include <assert.h>
#define PAN_ARCH """ + str(arch) + r"""
enum {
   MESA_SHADER_GEOMETRY,
   PANVK_GS_VARIANT_RAST,
   PANVK_GS_VARIANT_PASSTHROUGH,
};
struct panvk_shader_variant { int marker; };
struct panvk_shader {
   struct { int stage; } vk;
   struct panvk_shader_variant variants[3];
};
""" + match.group() + r"""
int main(void)
{
   struct panvk_shader shader = {
      .vk.stage = MESA_SHADER_GEOMETRY,
      .variants = {
         [PANVK_GS_VARIANT_RAST] = { .marker = 1 },
         [PANVK_GS_VARIANT_PASSTHROUGH] = { .marker = 2 },
      },
   };
   assert(panvk_rast_gs_variant(&shader)->marker == (PAN_ARCH == 11 ? 2 : 1));
   return 0;
}
""")

    def test_gpu_variant_gate_preserves_required_software_vs(self):
        patch = (ROOT / "patches/csf-v11/021-gpu-prerast-variant-gate-passthrough-base.patch").read_text()
        postimage = "\n".join(
            line[1:] if line.startswith(("+", " ")) else ""
            for line in patch.splitlines()
            if not line.startswith("+++")
        )
        match = re.search(
            r"const enum panvk_vs_variant last_variant\s*=.*?;",
            postimage, re.DOTALL,
        )
        self.assertIsNotNone(match)
        selection = re.sub(r"^\s*#.*$", "", match.group(), flags=re.MULTILINE)
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
enum panvk_vs_variant {
   PANVK_VS_VARIANT_HW,
   PANVK_VS_VARIANT_SW,
   PANVK_VS_VARIANT_GPU_LOWERED,
   PANVK_VS_VARIANT_GPU_PASSTHROUGH,
};
#define PANVK_DEBUG(flag) gpu_prerast
static enum panvk_vs_variant select_variant(bool gpu_prerast,
                                           bool needs_compute_vs)
{
   (void)needs_compute_vs;
""" + selection + r"""
   return last_variant;
}
int main(void)
{
   assert(select_variant(false, false) == PANVK_VS_VARIANT_HW);
   assert(select_variant(false, true) == PANVK_VS_VARIANT_SW);
   assert(select_variant(true, false) == PANVK_VS_VARIANT_GPU_PASSTHROUGH);
   assert(select_variant(true, true) == PANVK_VS_VARIANT_GPU_PASSTHROUGH);
   return 0;
}
""")

    def test_vertex_store_feature_respects_explicit_opt_out(self):
        source = (MESA / "src/panfrost/vulkan/panvk_vX_physical_device.c").read_text()
        drirc = (MESA / "src/panfrost/vulkan/panvk_drirc_gen.py").read_text()
        feature = re.search(
            r"\.vertexPipelineStoresAndAtomics\s*=\s*(.*?),\s*"
            r"\.fragmentStoresAndAtomics",
            source, re.DOTALL,
        )
        self.assertIsNotNone(feature, "Missing vertex store feature condition")
        self.assertRegex(
            drirc, r'B\("pan_enable_vertex_pipeline_stores_atomics",\s*True',
        )
        for arch in (9, 10, 11, 12, 13, 14):
            with self.subTest(arch=arch):
                run_c(r"""
#include <assert.h>
#include <stdbool.h>
#define PAN_ARCH """ + str(arch) + r"""
struct options { struct { bool enable_vertex_pipeline_stores_atomics;
                         bool force_enable_shader_atomics; } misc; };
struct instance { struct options drirc; };
static bool supported(const struct instance *instance)
{
   return """ + feature.group(1) + r""";
}
int main(void)
{
   struct instance instance = {0};
   assert(!supported(&instance));
   instance.drirc.misc.enable_vertex_pipeline_stores_atomics = true;
   assert(supported(&instance) == (PAN_ARCH >= 10));
   instance.drirc.misc.enable_vertex_pipeline_stores_atomics = false;
   instance.drirc.misc.force_enable_shader_atomics = true;
   assert(supported(&instance));
   return 0;
}
""")

    def test_bc_format_query_uses_effective_extended_flags(self):
        source = (MESA / "src/panfrost/vulkan/panvk_physical_device.c").read_text()
        helpers = (MESA / "src/vulkan/runtime/vk_physical_device.h").read_text()
        functions = []
        for name in ("vk_image_format_info_2_flags", "vk_image_format_info_2_usage"):
            match = re.search(
                rf"static inline VkImage(?:Create|Usage)Flags2KHR\n{name}"
                r"\([^)]*\)\n\{.*?\n\}",
                helpers, re.DOTALL,
            )
            self.assertIsNotNone(match, f"Missing {name}")
            functions.append(match.group())
        condition = re.search(
            r"if \(panvk_format_is_bc\(info->format\) &&.*?\)\)\s*goto unsupported;",
            source, re.DOTALL,
        )
        self.assertIsNotNone(condition, "Missing BC image format restriction")
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <vulkan/vulkan.h>
static const void *find_struct(const void *next, VkStructureType type)
{
   const VkBaseInStructure *p = next;
   while (p && p->sType != type)
      p = p->pNext;
   return p;
}
#define vk_find_struct_const(p, name) find_struct(p, VK_STRUCTURE_TYPE_##name)
static bool panvk_format_is_bc(VkFormat format)
{ return format == VK_FORMAT_BC1_RGBA_UNORM_BLOCK; }
""" + "\n".join(functions) + r"""
static bool accepted_by_bc_check(const VkPhysicalDeviceImageFormatInfo2 *info)
{
   const VkImageCreateFlags2KHR image_flags = vk_image_format_info_2_flags(info);
   const VkImageUsageFlags2KHR image_usage = vk_image_format_info_2_usage(info);
   (void)image_flags;
   (void)image_usage;
""" + condition.group() + r"""
   return true;
unsupported:
   return false;
}
int main(void)
{
   VkImageUsageFlags2CreateInfoKHR usage2 = {
      .sType = VK_STRUCTURE_TYPE_IMAGE_USAGE_FLAGS_2_CREATE_INFO_KHR,
      .usage = VK_IMAGE_USAGE_2_SAMPLED_BIT_KHR,
   };
   VkImageCreateFlags2CreateInfoKHR flags2 = {
      .sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_FLAGS_2_CREATE_INFO_KHR,
      .pNext = &usage2,
   };
   VkPhysicalDeviceImageFormatInfo2 info = {
      .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_IMAGE_FORMAT_INFO_2,
      .pNext = &flags2, .format = VK_FORMAT_BC1_RGBA_UNORM_BLOCK,
      .type = VK_IMAGE_TYPE_2D, .tiling = VK_IMAGE_TILING_OPTIMAL,
      .usage = VK_IMAGE_USAGE_SAMPLED_BIT,
   };
   const VkImageCreateFlags2KHR denied_flags[] = {
      VK_IMAGE_CREATE_2_SPARSE_BINDING_BIT_KHR,
      VK_IMAGE_CREATE_2_SPARSE_RESIDENCY_BIT_KHR,
      VK_IMAGE_CREATE_2_SPARSE_ALIASED_BIT_KHR,
      VK_IMAGE_CREATE_2_DISJOINT_BIT_KHR,
   };
   const VkImageUsageFlags2KHR denied_usages[] = {
      VK_IMAGE_USAGE_2_HOST_TRANSFER_BIT_KHR,
      VK_IMAGE_USAGE_2_STORAGE_BIT_KHR,
      VK_IMAGE_USAGE_2_COLOR_ATTACHMENT_BIT_KHR,
      VK_IMAGE_USAGE_2_INPUT_ATTACHMENT_BIT_KHR,
   };
   assert(accepted_by_bc_check(&info));
   for (unsigned i = 0; i < sizeof(denied_flags) / sizeof(denied_flags[0]); i++) {
      flags2.flags = denied_flags[i];
      assert(!accepted_by_bc_check(&info));
   }
   flags2.flags = 0;
   for (unsigned i = 0; i < sizeof(denied_usages) / sizeof(denied_usages[0]); i++) {
      usage2.usage = denied_usages[i];
      assert(!accepted_by_bc_check(&info));
   }
   usage2.usage = VK_IMAGE_USAGE_2_SAMPLED_BIT_KHR;
   info.flags = VK_IMAGE_CREATE_SPARSE_BINDING_BIT;
   info.usage = VK_IMAGE_USAGE_STORAGE_BIT;
   assert(accepted_by_bc_check(&info)); /* flags2 replaces legacy fields */
   info.pNext = NULL;
   assert(!accepted_by_bc_check(&info));
   info.flags = 0;
   assert(!accepted_by_bc_check(&info));
   info.usage = VK_IMAGE_USAGE_SAMPLED_BIT;
   assert(accepted_by_bc_check(&info));
   info.tiling = VK_IMAGE_TILING_LINEAR;
   assert(!accepted_by_bc_check(&info));
   info.tiling = VK_IMAGE_TILING_OPTIMAL;
   info.type = VK_IMAGE_TYPE_1D;
   assert(!accepted_by_bc_check(&info));
   info.format = VK_FORMAT_R8G8B8A8_UNORM;
   assert(accepted_by_bc_check(&info));
   return 0;
}
""", cc_args=("-I" + str(MESA / "include"),))

    def test_bc_raw_lazy_mode_does_not_discard_readable_blocks(self):
        source = (MESA / "src/panfrost/vulkan/panvk_image.c").read_text()
        match = re.search(
            r"static bool\npanvk_bc_raw_lazy_mode\(void\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        for mode, warning in (("NULL", 0), ('"lazy"', 1), ('"store"', 0),
                              ('"plane"', 0)):
            with self.subTest(mode=mode):
                run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <string.h>
static int warnings;
static const char *os_get_option(const char *name)
{ (void)name; return """ + mode + r"""; }
#define p_atomic_read(ptr) __atomic_load_n((ptr), __ATOMIC_SEQ_CST)
#define p_atomic_set(ptr, value) __atomic_store_n((ptr), (value), __ATOMIC_SEQ_CST)
#define p_atomic_xchg(ptr, value) __atomic_exchange_n((ptr), (value), __ATOMIC_SEQ_CST)
#define mesa_logw(...) (++warnings)
""" + match.group() + r"""
int main(void)
{
   assert(!panvk_bc_raw_lazy_mode());
   assert(warnings == """ + str(warning) + r""");
   return 0;
}
""")

    def test_bc6h_astc_signed_requires_explicit_mode_and_hardware(self):
        source = (MESA / "src/panfrost/vulkan/panvk_image.c").read_text()
        match = re.search(
            r"static bool\npanvk_bc_lowmem_astc\([^)]*\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        self.assertIsNotNone(match)
        cases = (
            ("NULL", 0, 0), ('"exact"', 0, 0), ('"astc"', 1, 0),
            ('"astc_sf"', 1, 1),
        )
        for mode, unsigned, signed in cases:
            with self.subTest(mode=mode):
                run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
typedef int VkFormat;
enum { VK_FORMAT_BC6H_UFLOAT_BLOCK, VK_FORMAT_BC6H_SFLOAT_BLOCK,
       PIPE_FORMAT_ASTC_4x4_FLOAT = 0 };
struct pan_format { bool hw; unsigned texfeat_bit; };
struct props { unsigned formats; };
struct gpu { struct props props; };
struct panvk_physical_device {
   struct { struct gpu *dev; } kmod;
   struct { struct pan_format all[1]; } formats;
};
static const char *os_get_option(const char *name)
{ (void)name; return """ + mode + r"""; }
#define p_atomic_read(ptr) __atomic_load_n((ptr), __ATOMIC_SEQ_CST)
#define p_atomic_set(ptr, value) __atomic_store_n((ptr), (value), __ATOMIC_SEQ_CST)
#define BITFIELD_BIT(bit) (1u << (bit))
#define mesa_logw(...) ((void)0)
static unsigned pan_query_compressed_formats(const struct props *props)
{ return props->formats; }
""" + match.group() + r"""
int main(void)
{
   struct gpu gpu = { .props.formats = 4 };
   struct panvk_physical_device dev = {
      .kmod.dev = &gpu, .formats.all[0] = { .hw = true, .texfeat_bit = 2 }
   };
   assert(panvk_bc_lowmem_astc(&dev, VK_FORMAT_BC6H_UFLOAT_BLOCK) == """ +
                      str(unsigned) + r""");
   assert(panvk_bc_lowmem_astc(&dev, VK_FORMAT_BC6H_SFLOAT_BLOCK) == """ +
                      str(signed) + r""");
   dev.formats.all[0].hw = false;
   assert(!panvk_bc_lowmem_astc(&dev, VK_FORMAT_BC6H_UFLOAT_BLOCK));
   dev.formats.all[0].hw = true;
   gpu.props.formats = 0;
   assert(!panvk_bc_lowmem_astc(&dev, VK_FORMAT_BC6H_UFLOAT_BLOCK));
   return 0;
}
""")

    def test_bc_decode_selects_compact_shadow_only_when_eligible(self):
        source = (MESA / "src/panfrost/vulkan/panvk_image.c").read_text()
        start = source.index("   image->plane_count = get_plane_count(image);")
        end = source.index("\n\n   /* Add any create/usage", start)
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
typedef int VkFormat;
static VkFormat alt_src;
enum { BC = 1, OTHER = 2, BC_NO_TRANSCODE = 3, VK_FORMAT_UNDEFINED = 0,
       VK_FORMAT_BC6H_UFLOAT_BLOCK = 4, VK_FORMAT_BC6H_SFLOAT_BLOCK = 5,
       VK_FORMAT_ASTC_4x4_SFLOAT_BLOCK = 400,
       VK_IMAGE_CREATE_MUTABLE_FORMAT_BIT = 1,
       VK_IMAGE_TYPE_2D = 2, VK_IMAGE_TYPE_3D = 3,
       IMAGE_3D = VK_IMAGE_TYPE_3D, VK_IMAGE_USAGE_TRANSFER_SRC_BIT = 1 };
struct gpu { struct { unsigned gpu_id; } props; };
struct panvk_physical_device {
   struct { struct gpu *dev; } kmod;
   bool emul, lowmem, astc;
};
struct device {
   struct panvk_physical_device *physical;
   struct { int needed; } bc_raw;
};
#define panvk_device device
struct panvk_image {
   struct {
      struct { struct device *device; } base;
      int format, image_type;
      unsigned usage, create_flags;
   } vk;
   unsigned plane_count;
   bool bc_emul, bc_gfx, wsi_swapchain_image, bc_no_raw, bc_raw_store, bc_raw_lazy;
   uint8_t bc_lowmem;
   int bc_format;
   VkFormat bc_alt_src, bc_alt_format;
   uint64_t bc_alt_offset;
};
struct wsi_image_create_info { int unused; };
typedef struct { const void *pNext; } VkImageCreateInfo;
static bool debug_BC_COMPUTE, debug_NO_GS, debug_BC_WIDE, allow_lowmem;
static bool bc6h_block_decode;
static bool want_raw_store;
#define PANVK_DEBUG(name) debug_##name
#define pan_arch(id) (id)
#define to_panvk_physical_device(physical) (physical)
#define to_panvk_device(device) (device)
#define p_atomic_read(ptr) (*(ptr))
#define vk_find_struct_const(next, type) (next)
static unsigned get_plane_count(const struct panvk_image *image)
{ (void)image; return 1; }
static bool panvk_format_is_bc(int format)
{ return format == BC || format == BC_NO_TRANSCODE ||
         format == VK_FORMAT_BC6H_UFLOAT_BLOCK ||
         format == VK_FORMAT_BC6H_SFLOAT_BLOCK; }
static bool panvk_bc_emul_enabled(const struct panvk_physical_device *dev)
{ return dev->emul; }
static inline int panvk_bc_compact_format(int format, bool wide)
{ return 100 + format + 10 * wide; }
static inline int panvk_bc_decoded_format(int format) { return 200 + format; }
static inline bool panvk_bc_lowmem_enabled(const struct panvk_physical_device *dev)
{ return dev->lowmem; }
static inline bool panvk_bc_lowmem_allowed(const struct panvk_image *image,
                                            const VkImageCreateInfo *info)
{ (void)image; (void)info; return allow_lowmem; }
static inline VkFormat panvk_bc_lowmem_format(int format)
{ return format == BC ? 301 : VK_FORMAT_UNDEFINED; }
static inline bool panvk_bc_raw_store_wanted(const struct panvk_image *image)
{ (void)image; return want_raw_store; }
static inline bool panvk_bc_lowmem_astc(const struct panvk_physical_device *dev,
                                        VkFormat format)
{ (void)format; return dev->astc; }
static inline bool panvk_bc_bc6h_block_decode(void) { return bc6h_block_decode; }
static inline bool panvk_bc_raw_lazy_mode(void) { return false; }
static VkFormat panvk_bc_alt_src(const struct panvk_image *image,
                                 const VkImageCreateInfo *info)
{ (void)image; (void)info; return alt_src; }
static void select_path(struct panvk_image *image, bool swapchain)
{
   struct wsi_image_create_info wsi;
   const VkImageCreateInfo info = { .pNext = swapchain ? &wsi : NULL };
   const VkImageCreateInfo *pCreateInfo = &info;
""" + source[start:end] + r"""
}
int main(void)
{
   struct gpu gpu = { .props.gpu_id = 11 };
   struct panvk_physical_device phys = { .kmod.dev = &gpu, .emul = true };
   struct device dev = { .physical = &phys };
   struct panvk_image image = {
      .vk.base.device = &dev, .vk.format = BC,
      .vk.image_type = VK_IMAGE_TYPE_2D,
   };
   select_path(&image, true);
   assert(image.bc_emul && image.bc_gfx && image.bc_format == 101 &&
          image.wsi_swapchain_image);
   debug_BC_WIDE = true;
   select_path(&image, false);
   assert(image.bc_gfx && image.bc_format == 111 && !image.wsi_swapchain_image);
   image.vk.image_type = IMAGE_3D;
   select_path(&image, false);
   assert(image.bc_emul && !image.bc_gfx && image.bc_format == 201);
   image.vk.image_type = VK_IMAGE_TYPE_2D;
   debug_BC_COMPUTE = true;
   select_path(&image, false);
   assert(!image.bc_gfx && image.bc_format == 201);
   debug_BC_COMPUTE = false;
   debug_NO_GS = true;
   select_path(&image, false);
   assert(!image.bc_gfx && image.bc_format == 201);
   debug_NO_GS = false;
   gpu.props.gpu_id = 9;
   select_path(&image, false);
   assert(!image.bc_gfx && image.bc_format == 201);
   phys.emul = false;
   image.bc_format = 0;
   select_path(&image, false);
   assert(!image.bc_emul && !image.bc_gfx && image.bc_format == 0);
   phys.emul = true;
   image.vk.format = OTHER;
   select_path(&image, false);
   assert(!image.bc_emul && !image.bc_gfx);
   gpu.props.gpu_id = 11;
   image.vk.format = BC;
   phys.lowmem = allow_lowmem = true;
   select_path(&image, false);
   assert(image.bc_lowmem == 1 && image.bc_no_raw && image.bc_format == 301);
   image.vk.usage = VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
   select_path(&image, false);
   assert(image.bc_lowmem == 1 && !image.bc_no_raw);
   want_raw_store = true;
   select_path(&image, false);
   assert(image.bc_lowmem == 1 && !image.bc_no_raw && image.bc_raw_store);
   image.vk.format = BC_NO_TRANSCODE;
   select_path(&image, false);
   assert(image.bc_lowmem == 2 && !image.bc_no_raw && image.bc_raw_store);
   want_raw_store = false;
   image.vk.format = BC_NO_TRANSCODE;
   image.vk.usage = 0;
   select_path(&image, false);
   assert(image.bc_lowmem == 2 && image.bc_no_raw && image.bc_format == 113);
   image.vk.usage = VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
   select_path(&image, false);
   assert(image.bc_lowmem == 0 && !image.bc_no_raw);
   image.vk.format = BC;
   image.vk.usage = 0;
   allow_lowmem = false;
   select_path(&image, false);
   assert(image.bc_lowmem == 0 && !image.bc_no_raw && image.bc_format == 111);
   allow_lowmem = true;
   debug_BC_COMPUTE = true;
   select_path(&image, false);
   assert(image.bc_lowmem == 0 && !image.bc_no_raw && image.bc_format == 201);
   debug_BC_COMPUTE = false;
   image.vk.format = VK_FORMAT_BC6H_UFLOAT_BLOCK;
   phys.astc = true;
   select_path(&image, false);
   assert(image.bc_lowmem == 3 && image.bc_no_raw &&
          image.bc_format == VK_FORMAT_ASTC_4x4_SFLOAT_BLOCK);
   image.vk.create_flags = VK_IMAGE_CREATE_MUTABLE_FORMAT_BIT;
   select_path(&image, false);
   assert(image.bc_lowmem == 2 && image.bc_no_raw && image.bc_format == 114);
   image.vk.create_flags = 0;
   image.vk.usage = VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
   want_raw_store = true;
   select_path(&image, false);
   assert(image.bc_lowmem == 3 && !image.bc_no_raw && image.bc_raw_store);
   phys.astc = false;
   select_path(&image, false);
   assert(image.bc_lowmem == 2 && image.bc_raw_store && image.bc_format == 114);
   phys.astc = true;
   image.vk.format = VK_FORMAT_BC6H_SFLOAT_BLOCK;
   image.vk.usage = 0;
   select_path(&image, false);
   assert(image.bc_lowmem == 3 && image.bc_no_raw &&
          image.bc_format == VK_FORMAT_ASTC_4x4_SFLOAT_BLOCK);
   image.vk.create_flags = VK_IMAGE_CREATE_MUTABLE_FORMAT_BIT;
   select_path(&image, false);
   assert(image.bc_lowmem == 2 && image.bc_no_raw && image.bc_format == 115);
   bc6h_block_decode = true;
   image.vk.usage = VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
   select_path(&image, false);
   assert(image.bc_lowmem == 4 && !image.bc_no_raw && image.bc_raw_store);
   image.vk.format = VK_FORMAT_BC6H_UFLOAT_BLOCK;
   want_raw_store = false;
   select_path(&image, false);
   assert(image.bc_lowmem == 4 && !image.bc_no_raw && !image.bc_raw_store);
   assert(image.bc_alt_src == VK_FORMAT_UNDEFINED &&
          image.bc_alt_format == VK_FORMAT_UNDEFINED);
   /* A second signedness keeps the raw blocks: no lowmem path. */
   alt_src = VK_FORMAT_BC6H_SFLOAT_BLOCK;
   image.vk.usage = 0;
   select_path(&image, false);
   assert(image.bc_lowmem == 0 && !image.bc_no_raw && !image.bc_raw_store &&
          image.bc_format == 114 &&
          image.bc_alt_src == VK_FORMAT_BC6H_SFLOAT_BLOCK &&
          image.bc_alt_format == 115);
   image.vk.format = BC;
   alt_src = BC_NO_TRANSCODE;
   select_path(&image, false);
   assert(image.bc_lowmem == 0 && !image.bc_no_raw && image.bc_format == 111 &&
          image.bc_alt_format == 113);
   debug_BC_COMPUTE = true;
   select_path(&image, false);
   assert(!image.bc_gfx && image.bc_format == 201 &&
          image.bc_alt_format == 203);
   debug_BC_COMPUTE = false;
   phys.emul = false;
   select_path(&image, false);
   assert(!image.bc_emul && image.bc_alt_src == VK_FORMAT_UNDEFINED &&
          image.bc_alt_format == VK_FORMAT_UNDEFINED);
   return 0;
}
""")

    def test_bc_mutable_other_signedness_samples_its_own_decode(self):
        vk = MESA / "src/panfrost/vulkan"
        header = (vk / "panvk_image.h").read_text()
        start = header.index("static inline VkFormat\npanvk_bc_other_sign(")
        other_sign = header[start:header.index("\n}\n", start) + 3]
        image_c = (vk / "panvk_image.c").read_text()
        start = image_c.index("static VkFormat\npanvk_bc_alt_src(")
        alt_src = image_c[start:image_c.index("\n}\n", start) + 3]
        view_c = (vk / "panvk_vX_image_view.c").read_text()
        start = view_c.index(
            "   if (image->bc_emul && panvk_format_is_bc(view->vk.view_format)) {")
        end = view_c.index("\n      if (view->vk.view_format == "
                           "VK_FORMAT_BC1_RGB_UNORM_BLOCK", start)
        view = view_c[start:end] + "\n   }\n"
        meta = (vk / "panvk_vX_cmd_meta.c").read_text()
        start = meta.index("static void\nbc_decode_region_gfx_raw(")
        gfx = meta[start:meta.index("static void\nbc_decode_region_gfx(", start)]
        start = meta.index("static void\nbc_decode_region(struct panvk_cmd_buffer")
        comp = meta[start:meta.index("/* BC lowmem transcoder", start)]
        # The decoders pick signedness from the pushed source format.
        rgtc = (vk / "bc/panvk_bc_rgtc.comp").read_text()
        self.assertRegex(rgtc, r"is_snorm = \(format == VK_FORMAT_BC4_SNORM_BLOCK")
        self.assertIn("is_signed = (format == VK_FORMAT_BC6H_SFLOAT_BLOCK)",
                      (vk / "bc/panvk_bc_bc6.comp").read_text())
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <vulkan/vulkan_core.h>
enum pipe_format { PIPE_DUMMY };
struct pan_image { int unused; };
struct panvk_image_plane { struct pan_image image; int plane; };
struct panvk_image {
   struct { VkFormat format; VkImageCreateFlags create_flags; } vk;
   bool bc_emul;
   VkFormat bc_format, bc_alt_src, bc_alt_format;
   struct panvk_image_plane bc_decoded, bc_alt_decoded;
   VkImage bc_shadow, bc_alt_shadow;
};
struct pan_image_plane_ref { const struct pan_image *image; int plane_idx; };
struct panvk_image_view {
   struct { VkFormat view_format; } vk;
   struct {
      enum pipe_format format;
      struct { bool hdr; } astc;
      struct pan_image_plane_ref planes[1];
   } pview;
};
struct panvk_cmd_buffer { int unused; };
struct bc_decode_src { uint64_t addr; };
#define vk_find_struct_const(next, type) \
   ((const VkImageFormatListCreateInfo *)(next))
static bool panvk_format_is_bc(VkFormat f)
{ return f >= VK_FORMAT_BC1_RGB_UNORM_BLOCK && f <= VK_FORMAT_BC7_SRGB_BLOCK; }
static enum pipe_format vk_format_to_pipe_format(VkFormat f)
{ return (enum pipe_format)f; }
static enum pipe_format panvk_bc_view_pfmt(const struct panvk_image *image,
                                           VkFormat view_format)
{ (void)view_format; return (enum pipe_format)image->bc_format; }
static bool util_format_is_astc_hdr(enum pipe_format f) { (void)f; return false; }
""" + other_sign + alt_src + r"""
/* Decoded content of each plane: the BC format it was decoded as. */
static VkFormat decoded_as[2];
static bool raw_on_second;
static int plane_id(const struct panvk_image *img, const void *dst)
{
   return dst == &img->bc_alt_decoded || dst == img->bc_alt_shadow;
}
static void bc_decode_region_gfx_one(struct panvk_cmd_buffer *cmdbuf,
                                     struct panvk_image *img, VkFormat src_format,
                                     VkImage shadow, VkFormat shadow_format,
                                     const VkImageSubresourceLayers *subres,
                                     VkOffset3D offset, VkExtent3D extent,
                                     const struct bc_decode_src *src,
                                     const struct bc_decode_src *raw)
{
   (void)cmdbuf; (void)subres; (void)offset; (void)extent; (void)src;
   int id = plane_id(img, shadow);
   assert(shadow_format == (id ? img->bc_alt_format : img->bc_format));
   decoded_as[id] = src_format;
   if (id)
      raw_on_second = raw != NULL;
}
static void bc_decode_region_one(struct panvk_cmd_buffer *cmdbuf,
                                 struct panvk_image *img, VkFormat src_format,
                                 const struct panvk_image_plane *dec,
                                 const VkImageSubresourceLayers *subres,
                                 VkOffset3D offset, VkExtent3D extent)
{
   (void)cmdbuf; (void)subres; (void)offset; (void)extent;
   decoded_as[plane_id(img, dec)] = src_format;
}
""" + gfx + comp + r"""
static void make_view(struct panvk_image *image, struct panvk_image_view *view,
                      VkFormat format)
{
   view->vk.view_format = format;
""" + view + r"""
}
static VkFormat sampled_as(struct panvk_image *image, VkFormat format)
{
   struct panvk_image_view v = {0};
   make_view(image, &v, format);
   if (v.pview.planes[0].image == &image->bc_alt_decoded.image) {
      assert(v.pview.format == (enum pipe_format)image->bc_alt_format);
      return decoded_as[1];
   }
   assert(v.pview.planes[0].image == &image->bc_decoded.image);
   return decoded_as[0];
}
static VkFormat pick(VkFormat f, VkImageCreateFlags flags,
                     const VkImageFormatListCreateInfo *list)
{
   struct panvk_image img = { .vk = { f, flags } };
   VkImageCreateInfo info = { .pNext = list };
   return panvk_bc_alt_src(&img, &info);
}
int main(void)
{
   const VkImageCreateFlags mut = VK_IMAGE_CREATE_MUTABLE_FORMAT_BIT;
   const VkFormat own_only[] = { VK_FORMAT_BC4_UNORM_BLOCK };
   const VkFormat both[] = { VK_FORMAT_BC4_UNORM_BLOCK,
                             VK_FORMAT_BC4_SNORM_BLOCK };
   VkImageFormatListCreateInfo list = {
      .sType = VK_STRUCTURE_TYPE_IMAGE_FORMAT_LIST_CREATE_INFO,
      .viewFormatCount = 1, .pViewFormats = own_only,
   };
   assert(pick(VK_FORMAT_BC4_UNORM_BLOCK, 0, NULL) == VK_FORMAT_UNDEFINED);
   assert(pick(VK_FORMAT_BC4_UNORM_BLOCK, mut, NULL) ==
          VK_FORMAT_BC4_SNORM_BLOCK);
   assert(pick(VK_FORMAT_BC4_UNORM_BLOCK, mut, &list) == VK_FORMAT_UNDEFINED);
   list.viewFormatCount = 2;
   list.pViewFormats = both;
   assert(pick(VK_FORMAT_BC4_UNORM_BLOCK, mut, &list) ==
          VK_FORMAT_BC4_SNORM_BLOCK);
   list.viewFormatCount = 0;
   assert(pick(VK_FORMAT_BC5_SNORM_BLOCK, mut, &list) ==
          VK_FORMAT_BC5_UNORM_BLOCK);
   assert(pick(VK_FORMAT_BC6H_UFLOAT_BLOCK, mut, NULL) ==
          VK_FORMAT_BC6H_SFLOAT_BLOCK);
   assert(pick(VK_FORMAT_BC6H_SFLOAT_BLOCK, mut, NULL) ==
          VK_FORMAT_BC6H_UFLOAT_BLOCK);
   assert(pick(VK_FORMAT_BC1_RGB_UNORM_BLOCK, mut, NULL) == VK_FORMAT_UNDEFINED);
   assert(pick(VK_FORMAT_BC7_UNORM_BLOCK, mut, NULL) == VK_FORMAT_UNDEFINED);

   static const VkFormat cases[][2] = {
      { VK_FORMAT_BC4_UNORM_BLOCK, VK_FORMAT_BC4_SNORM_BLOCK },
      { VK_FORMAT_BC4_SNORM_BLOCK, VK_FORMAT_BC4_UNORM_BLOCK },
      { VK_FORMAT_BC5_UNORM_BLOCK, VK_FORMAT_BC5_SNORM_BLOCK },
      { VK_FORMAT_BC6H_UFLOAT_BLOCK, VK_FORMAT_BC6H_SFLOAT_BLOCK },
   };
   struct panvk_cmd_buffer cmd;
   const VkImageSubresourceLayers sub = {0};
   const struct bc_decode_src src = {0}, raw = { 1 };
   for (unsigned i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
      for (int gfx = 0; gfx < 2; gfx++) {
         struct panvk_image img = {
            .vk = { cases[i][0], mut }, .bc_emul = true,
            .bc_format = VK_FORMAT_R16G16_UNORM,
            .bc_shadow = (VkImage)(uintptr_t)0x100,
         };
         img.bc_alt_src = panvk_bc_alt_src(&img, &(VkImageCreateInfo){0});
         img.bc_alt_format = VK_FORMAT_R16G16_SNORM;
         img.bc_alt_shadow = (VkImage)(uintptr_t)&img.bc_alt_decoded;
         decoded_as[0] = decoded_as[1] = VK_FORMAT_UNDEFINED;
         raw_on_second = true;
         if (gfx)
            bc_decode_region_gfx_raw(&cmd, &img, &sub, (VkOffset3D){0},
                                     (VkExtent3D){4, 4, 1}, &src, &raw);
         else
            bc_decode_region(&cmd, &img, &sub, (VkOffset3D){0},
                             (VkExtent3D){4, 4, 1});
         assert(sampled_as(&img, cases[i][0]) == cases[i][0]);
         assert(sampled_as(&img, cases[i][1]) == cases[i][1]);
         assert(!gfx || !raw_on_second);
      }
   }

   /* Without a second interpretation only one decode is made. */
   struct panvk_image img = {
      .vk = { VK_FORMAT_BC4_UNORM_BLOCK, 0 }, .bc_emul = true,
      .bc_format = VK_FORMAT_R16G16_UNORM,
   };
   decoded_as[0] = decoded_as[1] = VK_FORMAT_UNDEFINED;
   bc_decode_region(&cmd, &img, &sub, (VkOffset3D){0}, (VkExtent3D){4, 4, 1});
   assert(decoded_as[0] == VK_FORMAT_BC4_UNORM_BLOCK &&
          decoded_as[1] == VK_FORMAT_UNDEFINED);
   assert(sampled_as(&img, VK_FORMAT_BC4_UNORM_BLOCK) ==
          VK_FORMAT_BC4_UNORM_BLOCK);
   return 0;
}
""")

    def test_bc_shadow_layout_size_binding_and_init_failure(self):
        source = (MESA / "src/panfrost/vulkan/panvk_image.c").read_text()
        start = source.index("   if (image->bc_gfx) {",
                             source.index("panvk_image_init_layouts("))
        end = source.index("   } else if (image->bc_emul)", start)
        layout = source[start:end] + "   }\n"
        start = source.index("static uint64_t\npanvk_image_plane_size(")
        end = source.index("\n/* Report the VA ranges", start)
        size = source[start:end]
        start = source.index("      if (image->bc_emul) {",
                             source.index("panvk_image_bind(struct"))
        end = source.index("\n      panvk_image_report_binding", start)
        binding = source[start:end]
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
typedef int VkResult;
typedef struct { int unused; } VkImageCreateInfo;
typedef struct { int unused; } VkImageDrmFormatModifierListCreateInfoEXT;
enum { VK_SUCCESS = 0, VK_ERROR = -1, VK_FORMAT_UNDEFINED = 0 };
#define ALIGN_POT(v, a) (((v) + (a) - 1) & ~((a) - 1))
#define MAX2(a, b) ((a) > (b) ? (a) : (b))
struct pan_image_layout {
   struct { uint64_t offset_B; } slices[1];
   uint64_t data_size_B;
};
struct pan_plane { struct pan_image_layout layout; uint64_t base; };
struct panvk_image_plane {
   struct { struct pan_plane *planes[1]; } image;
   struct pan_plane plane;
};
struct panvk_image {
   struct { int unused; } vk;
   unsigned plane_count;
   bool bc_gfx, bc_emul, bc_no_raw, bc_raw_store;
   struct panvk_image_plane planes[1], bc_decoded, bc_alt_decoded;
   uint64_t bc_decoded_offset, bc_alt_offset;
   int bc_format, bc_alt_src, bc_alt_format;
   struct panvk_image *bc_shadow, *bc_alt_shadow;
};
struct panvk_device { int vk; };
struct panvk_device_memory { uint64_t addr; };
static bool fail_init;
static unsigned finished;
static int shadow_formats[2];
static unsigned shadow_infos;
static void panvk_bc_shadow_info(const struct panvk_image *image, int format,
                                 VkImageCreateInfo *info, ...)
{ (void)image; (void)info; shadow_formats[shadow_infos++ % 2] = format; }
static void vk_image_init(int *dev, void *image, VkImageCreateInfo *info)
{ (void)dev; (void)image; (void)info; }
static VkResult panvk_image_init(struct panvk_image *image, VkImageCreateInfo *info)
{
   (void)info;
   image->planes[0].plane.layout.slices[0].offset_B = 128;
   image->planes[0].plane.layout.data_size_B = 5000;
   return fail_init ? VK_ERROR : VK_SUCCESS;
}
static void vk_image_finish(void *image) { (void)image; finished++; }
static void panvk_image_plane_bind_mem(struct panvk_device *dev,
                                       struct panvk_image_plane *plane,
                                       struct panvk_device_memory *mem,
                                       uint64_t offset)
{ (void)dev; plane->plane.base = mem->addr + offset; }
#define panvk_image_from_handle(image) (image)
""" + size + r"""
static VkResult init_shadow_layout(struct panvk_image *image, uint64_t raw_size)
{
   struct panvk_device device, *dev = &device;
   struct { uint64_t offset_B; } plane_layout = { raw_size };
""" + layout + r"""
   return VK_SUCCESS;
}
static void bind_decoded(struct panvk_image *image, uint64_t offset,
                         struct panvk_device_memory *mem)
{
   struct panvk_device device, *dev = &device;
""" + binding + r"""
}
int main(void)
{
   struct panvk_image shadow = {0};
   struct panvk_image image = {
      .plane_count = 1, .bc_gfx = true, .bc_emul = true, .bc_shadow = &shadow,
      .planes[0].plane.layout.data_size_B = 4097,
   };
   struct panvk_device_memory mem = { .addr = 0x10000 };
   assert(init_shadow_layout(&image, 4097) == VK_SUCCESS);
   assert(finished == 1 && image.bc_decoded_offset == 8192);
   assert(image.bc_decoded.image.planes[0] == &image.bc_decoded.plane);
   assert(panvk_image_get_total_size(&image) == 8192 + 128 + 5000);
   bind_decoded(&image, 4096, &mem);
   assert(image.bc_decoded.plane.base == 0x10000 + 4096 + 8192);
   assert(shadow.planes[0].plane.base == image.bc_decoded.plane.base);

   image.planes[0].plane.layout.data_size_B = 65536;
   image.bc_raw_store = true;
   assert(init_shadow_layout(&image, 4097) == VK_SUCCESS);
   assert(image.bc_decoded_offset == 0);
   assert(panvk_image_get_total_size(&image) == 128 + 5000);
   image.bc_raw_store = false;
   image.bc_no_raw = true;
   assert(init_shadow_layout(&image, 4097) == VK_SUCCESS);
   assert(image.bc_decoded_offset == 0);
   assert(panvk_image_get_total_size(&image) == 128 + 5000);
   image.bc_no_raw = false;
   image.planes[0].plane.layout.data_size_B = 4097;
   image.bc_gfx = false;
   image.bc_shadow = NULL;
   image.bc_decoded_offset = 0;
   image.bc_decoded.plane.layout.slices[0].offset_B = 8192;
   assert(panvk_image_get_total_size(&image) == 8192 + 5000);
   bind_decoded(&image, 4096, &mem);
   assert(image.bc_decoded.plane.base == 0x10000 + 4096);

   image.bc_gfx = true;
   fail_init = true;
   assert(init_shadow_layout(&image, 4097) == VK_ERROR && finished == 4);

   /* Second signedness: its own shadow after the first one. */
   struct panvk_image alt_shadow = {0};
   fail_init = false;
   shadow_infos = 0;
   image.bc_shadow = &shadow;
   image.bc_alt_shadow = &alt_shadow;
   image.bc_format = 7;
   image.bc_alt_src = 9;
   image.bc_alt_format = 8;
   assert(init_shadow_layout(&image, 4097) == VK_SUCCESS && finished == 6);
   assert(shadow_infos == 2 && shadow_formats[0] == 7 &&
          shadow_formats[1] == 8);
   assert(image.bc_decoded_offset == 8192 &&
          image.bc_alt_offset == ALIGN_POT(8192 + 128 + 5000, 4096));
   assert(image.bc_alt_decoded.image.planes[0] == &image.bc_alt_decoded.plane);
   assert(panvk_image_get_total_size(&image) ==
          image.bc_alt_offset + 128 + 5000);
   bind_decoded(&image, 4096, &mem);
   assert(image.bc_decoded.plane.base == 0x10000 + 4096 + 8192);
   assert(image.bc_alt_decoded.plane.base ==
          0x10000 + 4096 + image.bc_alt_offset);
   assert(alt_shadow.planes[0].plane.base == image.bc_alt_decoded.plane.base);
   fail_init = true;
   assert(init_shadow_layout(&image, 4097) == VK_ERROR);
   return 0;
}
""")

    def test_geometry_passthrough_runs_clip_cull_fixup(self):
        source = (MESA / "src/panfrost/vulkan/panvk_vX_shader.c").read_text()
        start = source.index(
            "      nir_shader *pt_nir = panvk_gpu_prerast_gs_passthrough_nir(")
        end = source.index("\n      struct panvk_shader_desc_info", start)
        run_c(r"""
#include <assert.h>
typedef struct nir_shader { void *options; int marker; } nir_shader;
struct panvk_gpu_prerast_gs_info { unsigned scissor_clip_loc; };
struct out_types { int marker; };
struct shader_info { nir_shader *nir; };
static nir_shader pt;
static nir_shader *panvk_gpu_prerast_gs_passthrough_nir(
   void *options, const struct panvk_gpu_prerast_gs_info *gs,
   const struct out_types *types, unsigned scissor)
{
   assert(options && gs->scissor_clip_loc == scissor && types->marker == 7);
   pt.marker = 1;
   return &pt;
}
static inline nir_shader *panvk_fixup_gs_passthrough(
   const struct panvk_gpu_prerast_gs_info *gs, const nir_shader *nir,
   nir_shader *passthrough)
{
   assert(gs->scissor_clip_loc == 9 && nir->marker == 3 && passthrough == &pt);
   passthrough->marker = 2;
   return passthrough;
}
static nir_shader *build_passthrough(const struct shader_info *info,
                                     nir_shader *nir,
                                     struct panvk_gpu_prerast_gs_info *gs)
{
   struct out_types out_types = { .marker = 7 };
   (void)nir;
""" + source[start:end] + r"""
   return pt_nir;
}
int main(void)
{
   int options;
   nir_shader nir = { .options = &options, .marker = 3 };
   struct shader_info info = { .nir = &nir };
   struct panvk_gpu_prerast_gs_info gs = { .scissor_clip_loc = 9 };
   assert(build_passthrough(&info, &nir, &gs)->marker == 2);
   return 0;
}
""")

    def test_kbase_model_selection_supplies_core_and_feature_properties(self):
        patch = (ROOT / "patches/kbase-common/004-physical-device-kbase.patch").read_text()
        match = re.search(
            r"^\+   device->model = pan_get_model\(.*?;",
            patch, re.MULTILINE | re.DOTALL,
        )
        self.assertIsNotNone(match)
        call = re.sub(r"^\+", "", match.group(), flags=re.MULTILINE)
        run_c(r"""
#include <assert.h>
#include <stdint.h>
struct pan_model { int marker; };
struct pan_kmod_dev_props {
   uint64_t gpu_id, shader_present, gpu_features;
   uint32_t gpu_variant;
};
static unsigned pan_query_core_count(const struct pan_kmod_dev_props *props)
{
   return __builtin_popcountll(props->shader_present);
}
static const struct pan_model model = { .marker = 42 };
static const struct pan_model *pan_get_model(
   uint64_t gpu_id, uint32_t variant, unsigned cores, uint64_t features)
{
   assert(gpu_id == 0xb803 && variant == 2);
   assert(cores == 2 && features == 128);
   return &model;
}
int main(void)
{
   struct { struct pan_kmod_dev_props props; } kmod = {
      .props = { .gpu_id = 0xb803, .gpu_variant = 2,
                 .shader_present = 5, .gpu_features = 128 },
   };
   struct {
      struct { typeof(kmod) *dev; } kmod;
      const struct pan_model *model;
   } storage = { .kmod.dev = &kmod }, *device = &storage;
""" + call + r"""
   assert(device->model == &model);
   return 0;
}
""")

    def test_kbase_extension_dispatch_uses_instance_first(self):
        patch = (ROOT / "patches/kbase-common/004-physical-device-kbase.patch").read_text()
        match = re.search(
            r"^\+   panvk_arch_dispatch\(arch, get_physical_device_extensions,"
            r".*?&supported_extensions\);",
            patch, re.MULTILINE | re.DOTALL,
        )
        self.assertIsNotNone(match)
        call = re.sub(r"^\+", "", match.group(), flags=re.MULTILINE)
        run_c(r"""
#include <assert.h>
struct panvk_instance { int marker; };
struct panvk_physical_device { int marker; };
struct vk_device_extension_table { int ready; };
static void get_physical_device_extensions(
   const struct panvk_instance *instance,
   const struct panvk_physical_device *device,
   struct vk_device_extension_table *extensions)
{
   assert(instance->marker == 17);
   assert(device->marker == 42);
   extensions->ready = 1;
}
#define panvk_arch_dispatch(arch, function, ...) function(__VA_ARGS__)
int main(void)
{
   struct panvk_instance instance_storage = { .marker = 17 };
   struct panvk_physical_device device_storage = { .marker = 42 };
   struct panvk_instance *instance = &instance_storage;
   struct panvk_physical_device *device = &device_storage;
   struct vk_device_extension_table supported_extensions = {0};
""" + call + r"""
   assert(supported_extensions.ready);
   return 0;
}
""")

    def test_memory_budget_uses_the_kbase_character_node(self):
        source = (MESA / "src/panfrost/vulkan/panvk_physical_device.c").read_text()
        start = source.index("   dev_t budget_rdev = device->drm.render_rdev;")
        end = source.index("      return VK_ERROR_OUT_OF_HOST_MEMORY;", start)
        block = source[start:end + len("      return VK_ERROR_OUT_OF_HOST_MEMORY;")]
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <sys/stat.h>
#include <sys/types.h>
#define HAVE_PAN_KMOD_KBASE 1
#define VK_ERROR_INITIALIZATION_FAILED (-3)
#define VK_ERROR_OUT_OF_HOST_MEMORY (-1)
static struct stat next_stat;
static int stat_error, budget_calls, errors;
static dev_t budget_key;
static bool oom;
static int budget;
static int fake_fstat(int fd, struct stat *st)
{
   assert(fd == 42);
   *st = next_stat;
   return stat_error;
}
#define fstat fake_fstat
#define vk_errorf(instance, code, ...) (++errors, code)
static void *vk_memory_budget_acquire(dev_t key)
{
   budget_calls++;
   budget_key = key;
   return oom ? NULL : &budget;
}
struct test_device {
   struct { dev_t render_rdev; } drm;
   struct { struct { int fd; } *dev; } kmod;
   char kbase_node_path[16];
   struct { void *budget; } memory;
};
static int init(struct test_device *device)
{
""" + block + r"""
   return 0;
}
int main(void)
{
   struct test_device device = { .drm.render_rdev = 17,
                                .kbase_node_path = "/dev/mali0" };
   typeof(*device.kmod.dev) kmod = { .fd = 42 };
   device.kmod.dev = &kmod;
   next_stat.st_mode = S_IFCHR | 0600;
   next_stat.st_rdev = 99;
   assert(init(&device) == 0);
   assert(budget_key == 99 && device.memory.budget == &budget);
   device.kbase_node_path[0] = 0;
   stat_error = -1;
   assert(init(&device) == 0);
   assert(budget_key == 17 && budget_calls == 2);
   device.kbase_node_path[0] = '/';
   stat_error = -1;
   assert(init(&device) == VK_ERROR_INITIALIZATION_FAILED);
   assert(budget_calls == 2 && errors == 1);
   stat_error = 0;
   next_stat.st_mode = S_IFREG | 0600;
   assert(init(&device) == VK_ERROR_INITIALIZATION_FAILED);
   assert(budget_calls == 2 && errors == 2);
   next_stat.st_mode = S_IFCHR | 0600;
   oom = true;
   assert(init(&device) == VK_ERROR_OUT_OF_HOST_MEMORY);
   assert(device.memory.budget == NULL);
   return 0;
}
""")

    def test_failed_kbase_initialization_releases_its_budget(self):
        source = (MESA / "src/panfrost/vulkan/panvk_physical_device.c").read_text()
        start = source.index("fail_kbase:")
        end = source.index("   return result;", start) + len("   return result;")
        block = source[start:end]
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
struct fake_device {
   struct { void *budget; } memory;
   struct { void *instance; } vk;
   struct { void *dev; } kmod;
};
static unsigned freed, released, finished, destroyed;
static void free_disk_cache(struct fake_device *dev) { (void)dev; freed++; }
__attribute__((unused)) static void vk_memory_budget_release(void *budget)
{ assert(budget); released++; }
static void vk_physical_device_finish(void *vk) { (void)vk; finished++; }
static void pan_kmod_dev_destroy(void *dev) { assert(dev); destroyed++; }
static int fail(struct fake_device *device)
{
   int result = -1;
   goto fail_kbase;
""" + block + r"""
}
int main(void)
{
   struct fake_device device = { .kmod.dev = &device };
   assert(fail(&device) == -1);
   assert(freed == 1 && released == 0 && finished == 0 && destroyed == 1);
   device.memory.budget = &device;
   device.vk.instance = &device;
   assert(fail(&device) == -1);
   assert(freed == 2 && released == 1 && finished == 1 && destroyed == 2);
   return 0;
}
""")

    def test_viewport_varyings_skip_compute_lowered_prerasterization(self):
        source = (MESA / "src/panfrost/vulkan/panvk_vX_shader.c").read_text()
        start = source.index(
            "         struct pan_varying_layout varying_layout;",
            source.index("for (enum panvk_vs_variant v ="),
        )
        end = source.index(
            "         if (v == PANVK_VS_VARIANT_SW)\n"
            "            panvk_nir_lower_compute_vs(nir);", start,
        )
        block = source[start:end]
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#define PAN_ARCH 11
enum { PANVK_VS_VARIANT_HW, PANVK_VS_VARIANT_SW,
       PANVK_VS_VARIANT_GPU_LOWERED, PANVK_VS_VARIANT_GPU_PASSTHROUGH };
enum { MESA_SHADER_VERTEX, MESA_SHADER_COMPUTE };
struct pan_varying_layout { unsigned marker; };
struct nir_shader { struct { int stage; } info; unsigned num_outputs; };
struct panvk_shader {
   struct {
      struct { struct pan_varying_layout varyings; unsigned varying_count; } io;
      unsigned vp_scissor_loc;
   } gpu_prerast;
};
static unsigned collections, layouts;
static bool last_sw;
static void pan_varying_collect_formats(struct pan_varying_layout *layout,
                                        struct nir_shader *nir,
                                        unsigned arch, bool is_sw_vs)
{
   assert(nir->info.stage == MESA_SHADER_VERTEX);
   assert(arch == PAN_ARCH);
   layout->marker = 41;
   last_sw = is_sw_vs;
   collections++;
}
static void pan_build_varying_layout_compact(struct pan_varying_layout *layout,
                                              struct nir_shader *nir,
                                              unsigned arch)
{
   assert(nir->info.stage == MESA_SHADER_VERTEX);
   assert(arch == PAN_ARCH && layout->marker == 41);
   layout->marker = 42;
   layouts++;
}
static void check_variant(int v, unsigned vp_loc)
{
   bool gpu_lower = v == PANVK_VS_VARIANT_GPU_LOWERED;
   struct nir_shader data = {
      .info.stage = gpu_lower ? MESA_SHADER_COMPUTE : MESA_SHADER_VERTEX,
      .num_outputs = 3,
   }, *nir = &data;
   struct panvk_shader shader_data = {
      .gpu_prerast.io.varyings.marker = 9,
   }, *shader = &shader_data;
   struct {
      struct pan_varying_layout *varying_layout;
      bool skip_viewport_transform;
   } variant_inputs = {0};
   unsigned before = collections;
""" + block + r"""
   if (gpu_lower) {
      assert(collections == before && layouts == before);
      assert(variant_inputs.varying_layout == NULL);
   } else {
      assert(collections == before + 1 && layouts == before + 1);
      assert(last_sw == (v == PANVK_VS_VARIANT_SW));
      assert(variant_inputs.varying_layout != NULL);
      if (v == PANVK_VS_VARIANT_GPU_PASSTHROUGH && !vp_loc)
         assert(variant_inputs.varying_layout == &shader->gpu_prerast.io.varyings);
      else
         assert(variant_inputs.varying_layout->marker == 42);
   }
   if (v == PANVK_VS_VARIANT_HW)
      assert(shader->gpu_prerast.io.varyings.marker == 42 &&
             shader->gpu_prerast.io.varying_count == 3);
   assert(variant_inputs.skip_viewport_transform == (vp_loc != 0));
   assert(shader->gpu_prerast.vp_scissor_loc == vp_loc);
}
int main(void)
{
   check_variant(PANVK_VS_VARIANT_HW, 0);
   check_variant(PANVK_VS_VARIANT_SW, 0);
   check_variant(PANVK_VS_VARIANT_GPU_LOWERED, 0);
   check_variant(PANVK_VS_VARIANT_GPU_PASSTHROUGH, 0);
   check_variant(PANVK_VS_VARIANT_GPU_PASSTHROUGH, 5);
   return 0;
}
""")

    def test_kbase_exec_precedes_jit_with_kernel_page_sizes(self):
        source = (MESA / "src/panfrost/lib/kmod/kbase_kmod.c").read_text()
        begin = source.index("kbase_kmod_dev_create(int fd")
        start = source.index("   struct kbase_ioctl_mem_", begin)
        end = source.index("   struct kbase_kmod_dev *kbase_dev =", start)
        block = source[start:end]
        run_c(r"""
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <string.h>
#include "drm-uapi/mali_kbase_ioctl.h"
static uint64_t page_size;
static unsigned calls, warnings, fail_exec, fail_jit;
__attribute__((unused)) static uint64_t kbase_kmod_page_size(void)
{ return page_size; }
#define mesa_logw(...) (warnings++)
static int fake_ioctl(int fd, unsigned long request, void *data)
{
   assert(fd == 7);
   if (calls++ == 0) {
      struct kbase_ioctl_mem_exec_init *exec = data;
      assert(request == KBASE_IOCTL_MEM_EXEC_INIT);
      assert(exec->va_pages == (4ull << 30) / page_size);
      if (fail_exec) { errno = EINVAL; return -1; }
   } else {
      struct kbase_ioctl_mem_jit_init *jit = data;
      assert(request == KBASE_IOCTL_MEM_JIT_INIT);
      assert(jit->va_pages == (128ull << 30) / page_size);
      assert(jit->phys_pages == (128ull << 30) / page_size);
      assert(jit->max_allocations == 255);
      if (fail_jit) { errno = ENOMEM; return -1; }
   }
   return 0;
}
#define ioctl fake_ioctl
static void init(int fd)
{
""" + block + r"""
}
int main(void)
{
   const uint64_t sizes[] = { 4096, 16384 };
   for (unsigned i = 0; i < 2; i++) {
      page_size = sizes[i];
      calls = warnings = fail_exec = fail_jit = 0;
      init(7);
      assert(calls == 2 && warnings == 0);
      calls = warnings = 0;
      fail_exec = fail_jit = 1;
      init(7);
      assert(calls == 2 && warnings == 2);
   }
   return 0;
}
""", cc_args=(f"-I{MESA / 'include'}",))

    def test_kbase_dmabuf_import_preserves_gpu_va_and_ownership(self):
        source = (MESA / "src/panfrost/lib/kmod/kbase_kmod.c").read_text()
        start = source.index("static struct pan_kmod_bo *\nkbase_kmod_import_dmabuf(")
        end = source.index("\nstatic struct pan_kmod_bo *\nkbase_kmod_bo_alloc_dmabuf(", start)
        import_function = source[start:end]
        start = source.index("static void\nkbase_kmod_bo_free(")
        end = source.index("\n/*\n * The Kbase backend imports dma-bufs", start)
        free_function = source[start:end]
        run_c(r"""
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include "drm-uapi/mali_kbase_ioctl.h"
#define container_of(p, t, member) ((t *)((char *)(p) - offsetof(t, member)))
#define PAN_KMOD_BO_FLAG_GPU_UNCACHED (1u << 0)
#define PAN_KMOD_BO_FLAG_WB_MMAP (1u << 1)
#define PAN_KMOD_BO_FLAG_NO_MMAP (1u << 2)
#define PAN_KMOD_BO_FLAG_IMPORTED (1u << 3)
#define mesa_loge(...) ((void)0)
#define mesa_logw(...) ((void)0)
#define mesa_logi(...) ((void)0)
#define mesa_log(...) ((void)0)
#define p_atomic_read(p) (*(p))
#define p_atomic_inc_return(p) (++*(p))
static unsigned cmpxchg(unsigned *p, unsigned old, unsigned next)
{ unsigned prev = *p; if (prev == old) *p = next; return prev; }
#define p_atomic_cmpxchg cmpxchg
struct pan_kmod_dev { int fd; };
struct pan_kmod_vm { int unused; };
struct pan_kmod_bo { struct pan_kmod_dev *dev; uint64_t size; uint32_t flags; };
struct kbase_kmod_dev { struct pan_kmod_dev base; uint32_t next_handle; };
struct kbase_kmod_bo {
   struct pan_kmod_bo base;
   uint64_t gpu_va;
   void *cpu_ptr, *gpu_mapping;
   int dmabuf_fd;
   bool owns_cpu_mapping, same_va, cpu_gpu_coherent;
};
static uint64_t out_flags, freed_va;
static unsigned gpu_unmaps, cpu_unmaps, closes, region_frees, alloc_frees;
static int fail_at;
static uint64_t kbase_kmod_page_size(void) { return 4096; }
static void *pan_kmod_dev_alloc(struct pan_kmod_dev *dev, size_t size)
{ (void)dev; return fail_at == 1 ? NULL : calloc(1, size); }
static void pan_kmod_dev_free(struct pan_kmod_dev *dev, void *p)
{ (void)dev; alloc_frees++; free(p); }
static void pan_kmod_bo_init(struct pan_kmod_bo *bo, struct pan_kmod_dev *dev,
                            struct pan_kmod_vm *vm, uint64_t size,
                            uint32_t flags, unsigned handle)
{ (void)vm; (void)handle; bo->dev = dev; bo->size = size; bo->flags = flags; }
static void pan_kmod_bo_cleanup(struct pan_kmod_bo *bo) { (void)bo; }
static const char *fake_getenv(const char *name) { (void)name; return NULL; }
#define getenv fake_getenv
static int fake_fcntl(int fd, int cmd, int minfd)
{
   assert(fd == 40 && cmd == F_DUPFD_CLOEXEC && minfd == 3);
   return fail_at == 2 ? -1 : 41;
}
#define fcntl fake_fcntl
static int fake_close(int fd) { assert(fd == 41); closes++; return 0; }
#define close fake_close
static int fake_ioctl(int fd, unsigned long request, void *arg)
{
   assert(fd == 7);
   if (request == KBASE_IOCTL_MEM_IMPORT) {
      union kbase_ioctl_mem_import *req = arg;
      if (fail_at == 3) { errno = ENOMEM; return -1; }
      req->out.flags = out_flags;
      req->out.gpu_va = 0x100000;
      req->out.va_pages = 2;
      return 0;
   }
   assert(request == KBASE_IOCTL_MEM_FREE);
   freed_va = ((struct kbase_ioctl_mem_free *)arg)->gpu_addr;
   region_frees++;
   return 0;
}
#define ioctl fake_ioctl
static void *fake_mmap(void *addr, size_t size, int prot, int flags, int fd,
                       off_t offset)
{
   (void)addr; (void)prot; (void)flags;
   assert(size == 8192);
   if (fd == 7) {
      assert(offset == 0x100000);
      return fail_at == 4 ? MAP_FAILED : (void *)(uintptr_t)0x200000;
   }
   assert(fd == 41 && offset == 0);
   return fail_at == 5 ? MAP_FAILED : (void *)(uintptr_t)0x300000;
}
#define mmap fake_mmap
static int fake_munmap(void *addr, size_t size)
{
   assert(size == 8192);
   if (addr == (void *)(uintptr_t)0x200000) gpu_unmaps++;
   else { assert(addr == (void *)(uintptr_t)0x300000); cpu_unmaps++; }
   return 0;
}
#define munmap fake_munmap
""" + import_function + free_function + r"""
static void reset(unsigned flags, int failure)
{
   out_flags = flags;
   fail_at = failure;
   gpu_unmaps = cpu_unmaps = closes = region_frees = alloc_frees = 0;
   freed_va = 0;
}
int main(void)
{
   const unsigned cases[] = { 0, BASE_MEM_SAME_VA, BASE_MEM_NEED_MMAP,
                              BASE_MEM_SAME_VA | BASE_MEM_NEED_MMAP };
   struct kbase_kmod_dev dev = { .base.fd = 7 };
   for (unsigned i = 0; i < 4; i++) {
      bool same = (cases[i] & BASE_MEM_SAME_VA) != 0;
      for (unsigned no_mmap = 0; no_mmap < 2; no_mmap++) {
         reset(cases[i], 0);
         struct pan_kmod_bo *base = kbase_kmod_import_dmabuf(
            &dev.base, NULL, 40, 8192,
            no_mmap ? PAN_KMOD_BO_FLAG_NO_MMAP : 0, true);
         assert(base);
         struct kbase_kmod_bo *bo = container_of(base, struct kbase_kmod_bo, base);
         assert(bo->same_va == same);
         assert(bo->gpu_va == (same ? 0x200000 : 0x100000));
         assert((base->flags & PAN_KMOD_BO_FLAG_IMPORTED) != 0);
         assert(bo->owns_cpu_mapping == !no_mmap);
         kbase_kmod_bo_free(base);
         assert(closes == 1 && alloc_frees == 1 && gpu_unmaps == 1);
         assert(cpu_unmaps == !no_mmap && region_frees == !same);
         if (!same) assert(freed_va == 0x100000);
      }
      for (int failure = 1; failure <= 5; failure++) {
         reset(cases[i], failure);
         assert(!kbase_kmod_import_dmabuf(&dev.base, NULL, 40, 8192, 0, false));
         assert(alloc_frees == (failure != 1));
         assert(closes == (failure >= 3));
         assert(gpu_unmaps == (failure == 5) && cpu_unmaps == 0);
         assert(region_frees == (failure == 4 || (failure == 5 && !same)));
         if (region_frees) assert(freed_va == 0x100000);
      }
   }
   return 0;
}
""", cc_args=(f"-I{MESA / 'include'}",))

    def test_kbase_ion_fallback_queries_and_allocates_safely(self):
        source = (MESA / "src/panfrost/lib/kmod/kbase_kmod.c").read_text()
        start = source.index("struct kbase_ion_alloc {")
        end = source.index('#include "kbase_sync_provider.h"', start)
        definitions = source[start:end]
        start = source.index("   /* ION fallback", end)
        end = source.index("   if (!kbase_dev->base.props.gpu_id)", start)
        discovery = source[start:end]
        start = source.index("static struct pan_kmod_bo *\nkbase_kmod_bo_alloc_dmabuf(")
        end = source.index("\nstatic struct pan_kmod_bo *\nkbase_kmod_bo_alloc(", start)
        allocation = source[start:end]
        run_c(r"""
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <linux/dma-heap.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <sys/ioctl.h>
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define ALIGN_POT(x, a) (((x) + (a) - 1) & ~((a) - 1))
#define container_of(p, t, member) ((t *)((char *)(p) - offsetof(t, member)))
""" + definitions + r"""
_Static_assert(sizeof(struct kbase_ion_alloc) == 24, "ION allocation ABI");
_Static_assert(sizeof(struct kbase_ion_heap_data) == 52, "ION heap ABI");
_Static_assert(sizeof(struct kbase_ion_heap_query) == 24, "ION query ABI");
_Static_assert(offsetof(struct kbase_ion_heap_query, heaps) == 8, "ION pointer");
_Static_assert(_IOC_TYPE(KBASE_ION_IOC_ALLOC) == 'I' &&
               _IOC_NR(KBASE_ION_IOC_ALLOC) == 0 &&
               _IOC_SIZE(KBASE_ION_IOC_ALLOC) == 24 &&
               _IOC_DIR(KBASE_ION_IOC_ALLOC) == (_IOC_READ | _IOC_WRITE),
               "ION alloc ioctl");
_Static_assert(_IOC_TYPE(KBASE_ION_IOC_HEAP_QUERY) == 'I' &&
               _IOC_NR(KBASE_ION_IOC_HEAP_QUERY) == 8 &&
               _IOC_SIZE(KBASE_ION_IOC_HEAP_QUERY) == 24 &&
               _IOC_DIR(KBASE_ION_IOC_HEAP_QUERY) == (_IOC_READ | _IOC_WRITE),
               "ION query ioctl");
struct pan_kmod_dev { int unused; };
struct pan_kmod_bo { int unused; };
struct kbase_kmod_dev {
   struct pan_kmod_dev base;
   int dma_heap_fd;
   bool heap_is_ion;
   uint32_t ion_heap_mask;
};
static int scenario, opened, closed_ion, closed_alloc, warnings, errors, imported;
#define mesa_logw(...) (warnings++)
#define mesa_loge(...) (errors++)
#define mesa_logi(...) ((void)0)
static uint64_t kbase_kmod_page_size(void) { return 4096; }
static int fake_open(const char *path, int flags)
{
   assert(!strcmp(path, "/dev/ion"));
   assert((flags & O_CLOEXEC) && (flags & O_ACCMODE) == O_RDONLY);
   opened++;
   if (scenario == 1) { errno = ENOENT; return -1; }
   return 10;
}
#define open fake_open
static int fake_close(int fd)
{
   if (fd == 10) closed_ion++;
   else { assert(fd == 30); closed_alloc++; }
   return 0;
}
#define close fake_close
static int fake_fcntl(int fd, int command)
{
   assert(fd == 30 && command == F_GETFD);
   if (scenario == 8) return 0;
   if (scenario == 9) { errno = EBADF; return -1; }
   return FD_CLOEXEC;
}
#define fcntl fake_fcntl
static int fake_ioctl(int fd, unsigned long request, void *arg)
{
   if (request == KBASE_ION_IOC_HEAP_QUERY) {
      struct kbase_ion_heap_query *q = arg;
      assert(fd == 10 && q->cnt >= 32 && q->heaps);
      assert(!q->reserved0 && !q->reserved1 && !q->reserved2);
      if (scenario == 2) { errno = EIO; return -1; }
      struct kbase_ion_heap_data *heaps = (void *)(uintptr_t)q->heaps;
      if (scenario == 3) {
         q->cnt = 1; heaps[0].type = 1;
      } else if (scenario == 4) {
         q->cnt = 2; heaps[0].type = 0; heaps[0].heap_id = 32;
         heaps[1].type = 0; heaps[1].heap_id = 31;
      } else {
         q->cnt = 21;
         for (unsigned i = 0; i < 20; i++) heaps[i].type = 1;
         heaps[20].type = 0; heaps[20].heap_id = 5;
      }
      return 0;
   }
   if (request == KBASE_ION_IOC_ALLOC) {
      struct kbase_ion_alloc *a = arg;
      assert(fd == 10 && a->len == 8192 && a->flags == 1);
      assert(a->heap_id_mask == (1u << 5) && a->unused == 0);
      if (scenario == 5) { errno = ENOMEM; return -1; }
      if (scenario == 10) { a->fd = UINT32_MAX; return 0; }
      a->fd = 30;
      return 0;
   }
   assert(request == DMA_HEAP_IOCTL_ALLOC && fd == 9);
   struct dma_heap_allocation_data *a = arg;
   assert(a->len == 8192 && a->fd_flags == (O_RDWR | O_CLOEXEC));
   if (scenario == 6) { errno = ENOMEM; return -1; }
   a->fd = 30;
   return 0;
}
#define ioctl fake_ioctl
static struct pan_kmod_bo result;
static struct pan_kmod_bo *
kbase_kmod_import_dmabuf(struct pan_kmod_dev *dev, void *vm, int fd,
                         uint64_t size, uint32_t flags, bool external)
{
   (void)dev;
   assert(!vm && fd == 30 && size == 8192 && flags == 42 && !external);
   imported++;
   return scenario == 7 ? NULL : &result;
}
static void discover(struct kbase_kmod_dev *kbase_dev)
{
""" + discovery + r"""
}
""" + allocation + r"""
static void reset(int test)
{ scenario = test; opened = closed_ion = closed_alloc = warnings = errors = imported = 0; }
int main(void)
{
   struct kbase_kmod_dev dev = { .dma_heap_fd = 9 };
   reset(0); discover(&dev);
   assert(!opened && dev.dma_heap_fd == 9 && !dev.heap_is_ion);
   assert(kbase_kmod_bo_alloc_dmabuf(&dev.base, 5000, 42) == &result);
   assert(imported == 1 && closed_alloc == 1);
   for (int test = 1; test <= 3; test++) {
      reset(test); dev = (struct kbase_kmod_dev){ .dma_heap_fd = -1 };
      discover(&dev);
      assert(opened == 1 && dev.dma_heap_fd == -1 && !dev.heap_is_ion);
      assert(closed_ion == (test != 1));
      if (test == 2) assert(warnings > 0);
   }
   reset(4); dev = (struct kbase_kmod_dev){ .dma_heap_fd = -1 };
   discover(&dev);
   assert(dev.dma_heap_fd == 10 && dev.heap_is_ion &&
          dev.ion_heap_mask == (1u << 31) && warnings > 0);
   reset(0); dev = (struct kbase_kmod_dev){ .dma_heap_fd = -1 };
   discover(&dev);
   assert(dev.dma_heap_fd == 10 && dev.heap_is_ion && dev.ion_heap_mask == (1u << 5));
   assert(kbase_kmod_bo_alloc_dmabuf(&dev.base, 5000, 42) == &result);
   assert(imported == 1 && closed_alloc == 1);
   reset(5);
   assert(!kbase_kmod_bo_alloc_dmabuf(&dev.base, 5000, 42));
   assert(errors == 1 && imported == 0 && closed_alloc == 0);
   reset(7);
   assert(!kbase_kmod_bo_alloc_dmabuf(&dev.base, 5000, 42));
   assert(imported == 1 && closed_alloc == 1);
   for (int test = 8; test <= 10; test++) {
      reset(test);
      assert(!kbase_kmod_bo_alloc_dmabuf(&dev.base, 5000, 42));
      assert(errors == 1 && imported == 0 && closed_alloc == (test != 10));
   }
   dev.dma_heap_fd = 9; dev.heap_is_ion = false;
   reset(6);
   assert(!kbase_kmod_bo_alloc_dmabuf(&dev.base, 5000, 42));
   assert(errors == 1 && imported == 0 && closed_alloc == 0);
   return 0;
}
""", cc_args=("-fsanitize=undefined",))

    def test_memory_report_rate_limit_is_shared_by_concurrent_queues(self):
        source = (MESA / "src/panfrost/vulkan/panvk_priv_bo.c").read_text()
        header = (MESA / "src/panfrost/vulkan/panvk_priv_bo.h").read_text()
        image = (MESA / "src/panfrost/vulkan/panvk_image.c").read_text()
        start = source.index("void\npanvk_mem_report(")
        end = source.index("\n}", start) + 2
        image_start = image.index("void\npanvk_bc_raw_stats(")
        image_end = image.index("\n}", image_start) + 2
        kinds = re.search(r"enum panvk_mem_kind \{.*?\n\};", header, re.DOTALL)
        stats = re.search(r"struct panvk_mem_stats \{.*?\n\};", header, re.DOTALL)
        self.assertIsNotNone(kinds)
        self.assertIsNotNone(stats)
        flags = ("-pthread",)
        if os.environ.get("PANVK_TEST_TSAN") == "1":
            flags += ("-fsanitize=thread",)
        run_c(r"""
#include <assert.h>
#include <errno.h>
#include <inttypes.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stddef.h>
#include <string.h>
#define MAX2(a, b) ((a) > (b) ? (a) : (b))
#define MIN2(a, b) ((a) < (b) ? (a) : (b))
#define MIB(x) ((double)(x) / (1024.0 * 1024.0))
#define p_atomic_read_relaxed(p) __atomic_load_n((p), __ATOMIC_RELAXED)
#define p_atomic_set(p, v) __atomic_store_n((p), (v), __ATOMIC_SEQ_CST)
""" + kinds.group() + "\n" + stats.group() + r"""
struct panvk_mem_stats panvk_mem_stats;
struct vk_memory_budget { uint64_t used; };
struct panvk_physical_device { struct { struct vk_memory_budget *budget; } memory; };
struct panvk_device {
   struct { struct panvk_physical_device *physical; } vk;
   uint64_t gpu_prerast_allocated_B;
   struct { uint64_t resident_B, spilled_B; int needed; } bc_raw;
};
static pthread_mutex_t panvk_mem_report_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t bc_raw_lock = PTHREAD_MUTEX_INITIALIZER;
static uint64_t panvk_mem_report_last_ns, panvk_mem_report_start_ns;
static FILE *panvk_mem_report_fp;
static pthread_barrier_t entry;
static int gate = 1, reports;
static char last_report[1536];
static uint64_t fake_ns = 1000000000;
static void simple_mtx_lock(pthread_mutex_t *mutex)
{
   if (gate && mutex == &panvk_mem_report_lock)
      pthread_barrier_wait(&entry);
   pthread_mutex_lock(mutex);
}
#define simple_mtx_unlock(m) pthread_mutex_unlock(m)
static int panvk_mem_report_enabled(void) { return 1; }
static uint64_t os_time_get_nano(void) { return fake_ns; }
static int64_t debug_get_num_option(const char *key, int64_t value)
{ (void)key; return value; }
static const struct panvk_physical_device *
to_panvk_physical_device(struct panvk_physical_device *dev) { return dev; }
static uint64_t vk_memory_budget_used(struct vk_memory_budget *budget, int heap)
{ assert(heap == 0); return budget->used; }
static void os_get_available_system_memory(uint64_t *available) { *available = 0; }
static void panvk_mem_proc_status(uint64_t kb[4])
{ for (int i = 0; i < 4; i++) kb[i] = 0; }
static FILE *panvk_mem_report_file(void) { return NULL; }
""" + image[image_start:image_end] + r"""
static void mesa_logi(const char *format, const char *line)
{
   (void)format;
   reports++;
   snprintf(last_report, sizeof(last_report), "%s", line);
}
#define mesa_logw(...) ((void)fprintf(stderr, __VA_ARGS__))
""" + source[start:end] + r"""
static void *submit(void *data)
{
   panvk_mem_report(data, false);
   return NULL;
}
static void *modify_stats(void *data)
{
   struct panvk_device *device = data;
   for (unsigned i = 0; i < 1000; i++) {
      __atomic_store_n(&device->gpu_prerast_allocated_B, i, __ATOMIC_RELAXED);
      pthread_mutex_lock(&bc_raw_lock);
      device->bc_raw.resident_B = i;
      device->bc_raw.spilled_B = 1000 - i;
      pthread_mutex_unlock(&bc_raw_lock);
   }
   return NULL;
}
static void *report_stats(void *data)
{
   for (unsigned i = 0; i < 1000; i++)
      panvk_mem_report(data, true);
   return NULL;
}
int main(void)
{
   struct vk_memory_budget budget = { .used = 1572864 };
   struct panvk_physical_device physical = { .memory.budget = &budget };
   struct panvk_device device = {
      .vk.physical = &physical,
   };
   pthread_t threads[8];
   pthread_barrier_init(&entry, NULL, 8);
   for (unsigned i = 0; i < 8; i++)
      assert(!pthread_create(&threads[i], NULL, submit, &device));
   for (unsigned i = 0; i < 8; i++)
      assert(!pthread_join(threads[i], NULL));
   gate = 0;
   assert(reports == 1);
   assert(strstr(last_report, "devmem=1.5"));
   panvk_mem_report(&device, true);
   assert(reports == 2);
   fake_ns += 10000000000ull;
   panvk_mem_report(&device, false);
   assert(reports == 3);
   pthread_t writer, reporter;
   assert(!pthread_create(&writer, NULL, modify_stats, &device));
   assert(!pthread_create(&reporter, NULL, report_stats, &device));
   assert(!pthread_join(writer, NULL));
   assert(!pthread_join(reporter, NULL));
   assert(reports == 1003);
   return 0;
}
""", cc_args=flags)

    def test_memory_heap_peak_keeps_the_highest_concurrent_value(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_gpu_queue.c").read_text()
        header = (MESA / "src/panfrost/vulkan/panvk_priv_bo.h").read_text()
        start = source.index("static int\nkbase_heap_create_counted(")
        end = source.index("\n}", start) + 2
        helper = re.search(
            r"static inline void\npanvk_mem_stat_max\([^)]*\)\n\{.*?\n\}",
            header, re.DOTALL,
        )
        run_c(r"""
#include <assert.h>
#include <pthread.h>
#include <sched.h>
#include <stdbool.h>
#include <stdint.h>
struct pan_kmod_dev {};
struct {
   uint64_t heap_ctx_live, heap_ctx_peak, heap_init_B;
} panvk_mem_stats;
static _Thread_local bool first;
static bool first_read, second_done;
static uint64_t read_stat(uint64_t *value)
{
   uint64_t result = __atomic_load_n(value, __ATOMIC_RELAXED);
   if (first && value == &panvk_mem_stats.heap_ctx_peak && result == 0) {
      __atomic_store_n(&first_read, true, __ATOMIC_RELEASE);
      while (!__atomic_load_n(&second_done, __ATOMIC_ACQUIRE)) sched_yield();
   }
   return result;
}
#define p_atomic_read_relaxed(p) read_stat(p)
#define p_atomic_set(p, v) __atomic_store_n((p), (v), __ATOMIC_RELAXED)
#define p_atomic_add_return(p, v) \
   (__atomic_add_fetch((p), (v), __ATOMIC_RELAXED))
#define p_atomic_add(p, v) ((void)__atomic_fetch_add((p), (v), __ATOMIC_RELAXED))
static int kbase_kmod_csf_tiler_heap_create(
   struct pan_kmod_dev *dev, uint32_t chunk, uint32_t initial, uint32_t max,
   uint32_t target, uint32_t group, uint64_t *ctx, uint64_t *first_chunk)
{
   (void)dev; (void)chunk; (void)initial; (void)max; (void)target;
   (void)group; (void)ctx; (void)first_chunk;
   return 0;
}
""" + (helper.group() if helper else "") + "\n" + source[start:end] + r"""
static void *create(void *arg)
{
   first = arg != NULL;
   uint64_t ctx, chunk;
   assert(!kbase_heap_create_counted(NULL, 64, 1, 4, 1, 0, &ctx, &chunk));
   if (!first)
      __atomic_store_n(&second_done, true, __ATOMIC_RELEASE);
   return NULL;
}
int main(void)
{
   pthread_t a, b;
   assert(!pthread_create(&a, NULL, create, (void *)1));
   while (!__atomic_load_n(&first_read, __ATOMIC_ACQUIRE)) sched_yield();
   assert(!pthread_create(&b, NULL, create, NULL));
   assert(!pthread_join(a, NULL));
   assert(!pthread_join(b, NULL));
   assert(panvk_mem_stats.heap_ctx_live == 2);
   assert(panvk_mem_stats.heap_ctx_peak == 2);
   return 0;
}
""", cc_args=("-pthread",))

    def test_memory_heap_counter_retains_failed_terminations(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_gpu_queue.c").read_text()
        start = source.index("static void\nkbase_heap_destroy_counted(")
        end = source.index("\n}", start) + 2
        run_c(r"""
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
struct pan_kmod_dev {};
static struct { uint64_t heap_ctx_live; } panvk_mem_stats = {2};
static int term_result;
static int kbase_kmod_csf_tiler_heap_destroy(struct pan_kmod_dev *dev,
                                              uint64_t ctx)
{ (void)dev; (void)ctx; return term_result; }
#define p_atomic_dec(p) __atomic_sub_fetch((p), 1, __ATOMIC_RELAXED)
""" + source[start:end] + r"""
int main(void)
{
   term_result = -1;
   kbase_heap_destroy_counted(NULL, 1);
   assert(panvk_mem_stats.heap_ctx_live == 2);
   term_result = 0;
   kbase_heap_destroy_counted(NULL, 2);
   assert(panvk_mem_stats.heap_ctx_live == 1);
   return 0;
}
""")

    def test_heap_chunk_configuration_is_per_device_and_validated(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_gpu_queue.c").read_text()
        start = source.index("static void\nkbase_heap_chunks(")
        end = source.index("\n}", start) + 2
        run_c(r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define MAX2(a, b) ((a) > (b) ? (a) : (b))
#define MIN2(a, b) ((a) < (b) ? (a) : (b))
#define p_atomic_read(p) __atomic_load_n((p), __ATOMIC_RELAXED)
#define p_atomic_set(p, v) __atomic_store_n((p), (v), __ATOMIC_RELAXED)
struct panvk_physical_device {
   struct { struct { uint32_t initial_chunks, max_chunks, chunk_size; } tiler; } csf;
};
static const char *option;
static int warnings;
static const char *os_get_option(const char *name)
{ assert(!strcmp(name, "PANVK_KBASE_HEAP_CHUNKS")); return option; }
#define mesa_logi(...) ((void)0)
#define mesa_logw(...) ((void)++warnings)
""" + source[start:end] + r"""
int main(void)
{
   struct panvk_physical_device a = { .csf.tiler = {10, 400, 1048576} };
   struct panvk_physical_device b = { .csf.tiler = {2, 800, 1048576} };
   uint32_t initial, max;
   kbase_heap_chunks(&a, &initial, &max);
   assert(initial == 4 && max == 400);
   kbase_heap_chunks(&b, &initial, &max);
   assert(initial == 2 && max == 800);
   option = "10,400";
   kbase_heap_chunks(&a, &initial, &max);
   assert(initial == 10 && max == 400);
   option = "12";
   kbase_heap_chunks(&a, &initial, &max);
   assert(initial == 12 && max == 400);
   const char *invalid[] = {
      "0", "4,", "8,4", "8,4097", "4foo", "4,400x", "-1",
      "4294967296000000000000",
   };
   for (unsigned i = 0; i < sizeof(invalid) / sizeof(invalid[0]); i++) {
      option = invalid[i];
      int before = warnings;
      kbase_heap_chunks(&a, &initial, &max);
      assert(initial == 4 && max == 400 && warnings == before + 1);
   }
   return 0;
}
""")

    def test_heap_term_backlog_is_bounded_and_falls_back_to_sync(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_gpu_queue.c").read_text()
        start = source.index("static void\nkbase_heap_term_push(")
        end = source.index("\n}", start) + 2
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
struct pan_kmod_dev {};
struct panvk_device { struct { struct pan_kmod_dev *dev; } kmod; };
struct panvk_gpu_queue {
   struct { struct { void *device; } base; } vk;
   struct {
      int lock, fence;
      bool enabled, queued;
      uint32_t count;
      uint64_t ctxs[16];
   } kbase_heap_term;
   struct { int thread; } kbase_spare_heap;
};
static struct { uint64_t heap_term_queued_max, heap_term_sync; } panvk_mem_stats;
static uint32_t limit;
static unsigned jobs, waits, destroyed;
static uint64_t terminated[20];
static struct panvk_device *to_panvk_device(void *dev) { return dev; }
static void mtx_lock(int *lock) { (void)lock; }
static void mtx_unlock(int *lock) { (void)lock; }
static uint32_t kbase_heap_term_max(void) { return limit; }
static void panvk_mem_stat_max(uint64_t *stat, uint64_t value)
{ if (value > *stat) *stat = value; }
#define p_atomic_inc(p) (++*(p))
static void util_queue_fence_wait(int *fence) { (void)fence; waits++; }
static void kbase_heap_term_job(void *a, void *b, int c)
{ (void)a; (void)b; (void)c; }
static void util_queue_add_job(int *thread, void *job, int *fence,
                               void (*execute)(void *, void *, int),
                               void *cleanup, unsigned size)
{
   (void)thread; (void)job; (void)fence; (void)execute; (void)cleanup; (void)size;
   jobs++;
}
static void kbase_heap_destroy_counted(struct pan_kmod_dev *dev, uint64_t ctx)
{ (void)dev; terminated[destroyed++] = ctx; }
""" + source[start:end] + r"""
int main(void)
{
   struct panvk_device dev = {0};
   struct panvk_gpu_queue q = {
      .vk.base.device = &dev, .kbase_heap_term.enabled = true,
   };
   uint64_t ctxs[20];
   for (unsigned i = 0; i < 20; i++) ctxs[i] = i + 1;
   limit = 2;
   kbase_heap_term_push(&q, ctxs, 5);
   assert(q.kbase_heap_term.count == 2 && q.kbase_heap_term.queued);
   assert(q.kbase_heap_term.ctxs[0] == 1 && q.kbase_heap_term.ctxs[1] == 2);
   assert(jobs == 1 && waits == 1 && destroyed == 3);
   assert(terminated[0] == 3 && terminated[2] == 5);
   assert(panvk_mem_stats.heap_term_queued_max == 2);
   assert(panvk_mem_stats.heap_term_sync == 3);
   kbase_heap_term_push(&q, ctxs + 5, 1);
   assert(jobs == 1 && destroyed == 4 && terminated[3] == 6);
   q.kbase_heap_term.count = 0;
   q.kbase_heap_term.queued = false;
   limit = 0;
   kbase_heap_term_push(&q, ctxs, 2);
   assert(!q.kbase_heap_term.count && !q.kbase_heap_term.queued);
   assert(jobs == 1 && destroyed == 6);
   q.kbase_heap_term.enabled = false;
   limit = 16;
   kbase_heap_term_push(&q, ctxs, 1);
   assert(!q.kbase_heap_term.count && destroyed == 7);
   q.kbase_heap_term.enabled = true;
   kbase_heap_term_push(&q, ctxs, 20);
   assert(q.kbase_heap_term.count == 16 && destroyed == 11);
   assert(jobs == 2 && panvk_mem_stats.heap_term_queued_max == 16);
   return 0;
}
""")

    def test_heap_term_limit_rejects_malformed_and_reports_clamping(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_gpu_queue.c").read_text()
        start = source.index("static uint32_t\nkbase_heap_term_max(")
        end = source.index("\n}", start) + 2
        cases = [
            ("", 2, 0), ("0", 0, 0), ("2", 2, 0), ("16", 16, 0),
            ("-3", 0, 1), ("19", 16, 1), ("bad", 2, 1), ("7junk", 2, 1),
            ("9999999999999999999999", 2, 1),
        ]
        for value, expected, warning in cases:
            with self.subTest(value=value):
                run_c(r"""
#include <assert.h>
#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdlib.h>
#define PANVK_KBASE_HEAP_TERM_MAX 16
#define CLAMP(v, low, high) ((v) < (low) ? (low) : (v) > (high) ? (high) : (v))
#define p_atomic_read(p) __atomic_load_n((p), __ATOMIC_RELAXED)
#define p_atomic_set(p, v) __atomic_store_n((p), (v), __ATOMIC_RELAXED)
static int warnings;
static const char *os_get_option(const char *name) { return getenv(name); }
static __attribute__((unused)) int64_t
debug_get_num_option(const char *name, int64_t fallback)
{
   const char *str = os_get_option(name);
   if (!str) return fallback;
   char *end;
   int64_t n = strtoll(str, &end, 0);
   return end == str ? fallback : n;
}
#define mesa_logw(...) ((void)++warnings)
""" + source[start:end] + r"""
int main(void)
{
   assert(!setenv("PANVK_KBASE_HEAP_TERM_MAX", """ + '"' + value + '"' + r""", 1));
   assert(kbase_heap_term_max() == """ + str(expected) + r""");
   assert(warnings == """ + str(warning) + r""");
   return 0;
}
""")

    def test_bc_raw_pinning_obeys_never_and_threshold(self):
        source = (MESA / "src/panfrost/vulkan/panvk_image.c").read_text()
        start = source.index("static uint32_t\nbc_raw_pin_after(")
        end = source.index("\n}", start) + 2
        account = source.index("         p_atomic_inc(&panvk_mem_stats.bc_remats);", end)
        account_end = source.index("\n      }\n   }\n   if (!from_file)", account)
        cases = [
            ("0", "UINT32_MAX - 1", "UINT32_MAX", False, 0),
            ("2", "0", "2", True, 0),
            ("4294967295", "UINT32_MAX - 1", "UINT32_MAX", True, 0),
            ("-1", "0", "2", False, 1),
            ("3junk", "0", "2", False, 1),
            ("4294967296", "0", "2", False, 1),
        ]
        for value, initial, expected, pinned, warning in cases:
            with self.subTest(value=value):
                run_c(r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#define MIN2(a, b) ((a) < (b) ? (a) : (b))
#define p_atomic_read(p) __atomic_load_n((p), __ATOMIC_RELAXED)
#define p_atomic_set(p, v) __atomic_store_n((p), (v), __ATOMIC_RELAXED)
#define p_atomic_inc(p) (++*(p))
static struct { uint64_t bc_remats, bc_pins; } panvk_mem_stats;
static int warnings;
struct panvk_bc_raw { uint32_t remat; bool pinned; };
static const char *os_get_option(const char *name) { return getenv(name); }
static __attribute__((unused)) int64_t
debug_get_num_option(const char *name, int64_t fallback)
{
   const char *value = os_get_option(name);
   return value ? strtoll(value, NULL, 0) : fallback;
}
#define mesa_logw(...) ((void)++warnings)
""" + source[start:end] + r"""
static void record(struct panvk_bc_raw *raw)
{
""" + source[account:account_end] + r"""
}
int main(void)
{
   assert(!setenv("PANVK_BC_RAW_PIN", """ + '"' + value + '"' + r""", 1));
   struct panvk_bc_raw raw = { .remat = """ + initial + r""" };
   record(&raw);
   record(&raw);
   assert(raw.remat == """ + expected + r""");
   assert(raw.pinned == """ + ("true" if pinned else "false") + r""");
   assert(warnings == """ + str(warning) + r""");
   return 0;
}
""")

    def test_xcb_event_symbols_are_resolved_by_the_real_loader(self):
        source = (MESA / "src/vulkan/wsi/wsi_x11_dlopen.c").read_text()
        source = re.sub(r"^#include .*\n", "", source, flags=re.MULTILINE)
        asm = source.index('   __asm__(".text\\n"')
        start = source.rfind("#define S(sym)", 0, asm)
        end = source.index("#undef S", asm) + len("#undef S")
        source = source[:start] + source[end:]
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define RTLD_NOW 1
#define RTLD_LOCAL 0
#define mesa_loge(...) ((void)fprintf(stderr, __VA_ARGS__))
typedef struct { const char *name; int global_id; } xcb_extension_t;
typedef int once_flag;
#define ONCE_FLAG_INIT 0
static void call_once(once_flag *once, void (*fn)(void))
{
   if (!*once) { *once = 1; fn(); }
}
static int marker;
static unsigned observed;
static void *dlopen(const char *name, int flags) { return &marker; }
static const char *dlerror(void) { return "mock loader"; }
static void *dlsym(void *handle, const char *name)
{
   if (!strcmp(name, "xcb_connect")) observed |= 1;
   if (!strcmp(name, "xcb_connection_has_error")) observed |= 2;
   if (!strcmp(name, "xcb_disconnect")) observed |= 4;
   if (!strcmp(name, "xcb_get_file_descriptor")) observed |= 8;
   return &marker;
}
""" + source + r"""
int main(void)
{
   assert(wsi_x11_dlopen());
   assert(observed == 15);
   assert(wsi_x11_dl_xcb_connect == &marker);
   assert(wsi_x11_dl_xcb_connection_has_error == &marker);
   assert(wsi_x11_dl_xcb_disconnect == &marker);
   assert(wsi_x11_dl_xcb_get_file_descriptor == &marker);
   return 0;
}
""")


if __name__ == "__main__":
    unittest.main()
