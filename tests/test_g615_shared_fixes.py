import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MESA = Path(os.environ.get("PANVK_MESA_SOURCE", ROOT / "work/mesa"))


def run_c(source):
    with tempfile.TemporaryDirectory(prefix="panvk-g615-shared-") as temp:
        code = Path(temp) / "test.c"
        binary = Path(temp) / "test"
        code.write_text(source)
        result = subprocess.run(
            [os.environ.get("CC", "cc"), "-std=gnu11", "-Wall", "-Werror",
             str(code), "-o", str(binary)], capture_output=True, text=True)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)
        subprocess.run([str(binary)], check=True)


class G615SharedFixTests(unittest.TestCase):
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
static void *get_memory_budget(dev_t key)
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
   stat_error = -1;
   assert(init(&device) == VK_ERROR_INITIALIZATION_FAILED);
   assert(budget_calls == 1 && errors == 1);
   stat_error = 0;
   next_stat.st_mode = S_IFREG | 0600;
   assert(init(&device) == VK_ERROR_INITIALIZATION_FAILED);
   assert(budget_calls == 1 && errors == 2);
   next_stat.st_mode = S_IFCHR | 0600;
   oom = true;
   assert(init(&device) == VK_ERROR_OUT_OF_HOST_MEMORY);
   assert(device.memory.budget == NULL);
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
