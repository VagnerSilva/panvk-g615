"""Exercise Kbase GPU semaphore wait planning against the selected Mesa tree."""

import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
MESA = Path(os.environ.get("MESA", ROOT / "work/mesa"))


def run_c(source):
    with tempfile.TemporaryDirectory(prefix="panvk-kbase-waits-") as tmp:
        code = Path(tmp) / "test.c"
        binary = Path(tmp) / "test"
        code.write_text(source)
        result = subprocess.run(
            [os.environ.get("CC", "cc"), "-std=gnu11", "-Wall", "-Werror",
             str(code), "-o", str(binary)],
            capture_output=True, text=True,
        )
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)
        subprocess.run([str(binary)], check=True, timeout=10)


class KbaseGpuWaitTests(unittest.TestCase):
    def test_device_regression_selects_compatible_resource_memory(self):
        source = (ROOT / "device/csf-event-regression.c").read_text()
        selector = re.search(
            r"static uint32_t\nfind_memory_type\([^)]*\)\n\{.*?\n\}",
            source, re.DOTALL,
        )
        buffer = re.search(
            r"static int\nmake_buf\([^)]*\)\n\{.*?\n\}", source, re.DOTALL,
        )
        image = re.search(
            r"   VkMemoryRequirements requirements;\n"
            r"   g->GetImageMemoryRequirements\(g->dev, image, &requirements\);"
            r".*?(?=   VkImageViewCreateInfo view_info)",
            source, re.DOTALL,
        )
        ring = re.search(
            r"   VkMemoryRequirements mr;\n"
            r"   g->GetImageMemoryRequirements\(g->dev, img, &mr\);"
            r".*?(?=   VkImageViewCreateInfo vi)",
            source, re.DOTALL,
        )
        self.assertIsNotNone(buffer)
        self.assertIsNotNone(image)
        self.assertIsNotNone(ring)

        harness = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO 1
#define VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO 2
#define VK_SHARING_MODE_EXCLUSIVE 0
#define VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT 1u
#define VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT 2u
#define VK_MEMORY_PROPERTY_HOST_COHERENT_BIT 4u
#define CK(expr, what) do { if ((expr) != 0) return 1; } while (0)
typedef uint64_t VkDeviceSize;
typedef uint32_t VkBufferUsageFlags, VkMemoryPropertyFlags;
typedef int VkDevice, VkBuffer, VkImage, VkDeviceMemory;
typedef struct { VkMemoryPropertyFlags propertyFlags; } VkMemoryType;
typedef struct {
   uint32_t memoryTypeCount;
   VkMemoryType memoryTypes[32];
} VkPhysicalDeviceMemoryProperties;
typedef struct {
   int sType;
   VkDeviceSize size;
   VkBufferUsageFlags usage;
   int sharingMode;
} VkBufferCreateInfo;
typedef struct {
   VkDeviceSize size;
   uint32_t memoryTypeBits;
} VkMemoryRequirements;
typedef struct {
   int sType;
   VkDeviceSize allocationSize;
   uint32_t memoryTypeIndex;
} VkMemoryAllocateInfo;
struct gpu {
   VkDevice dev;
   uint32_t mem_host, mem_local;
   VkPhysicalDeviceMemoryProperties memory;
   int (*CreateBuffer)(VkDevice, const VkBufferCreateInfo *, const void *, VkBuffer *);
   void (*GetBufferMemoryRequirements)(VkDevice, VkBuffer, VkMemoryRequirements *);
   void (*GetImageMemoryRequirements)(VkDevice, VkImage, VkMemoryRequirements *);
   int (*AllocateMemory)(VkDevice, const VkMemoryAllocateInfo *, const void *, VkDeviceMemory *);
   int (*BindBufferMemory)(VkDevice, VkBuffer, VkDeviceMemory, VkDeviceSize);
   int (*BindImageMemory)(VkDevice, VkImage, VkDeviceMemory, VkDeviceSize);
   int (*MapMemory)(VkDevice, VkDeviceMemory, VkDeviceSize, VkDeviceSize, int, void **);
};
struct buf { VkBuffer b; VkDeviceMemory m; void *p; };
static uint32_t allowed, selected, allocations;
static int mapped;
static int create_buffer(VkDevice d, const VkBufferCreateInfo *info,
                         const void *a, VkBuffer *b)
{ (void)d; (void)info; (void)a; *b = 1; return 0; }
static void requirements(VkDevice d, int obj, VkMemoryRequirements *r)
{ (void)d; (void)obj; r->size = 64; r->memoryTypeBits = allowed; }
static int allocate(VkDevice d, const VkMemoryAllocateInfo *info,
                    const void *a, VkDeviceMemory *m)
{
   (void)d; (void)a; selected = info->memoryTypeIndex; allocations++;
   *m = (int)selected + 1; return 0;
}
static int bind_memory(VkDevice d, int obj, VkDeviceMemory m, VkDeviceSize off)
{ (void)d; (void)obj; (void)off; return (allowed & (1u << (m - 1))) ? 0 : -1; }
static int map_memory(VkDevice d, VkDeviceMemory m, VkDeviceSize off,
                      VkDeviceSize size, int flags, void **p)
{ (void)d; (void)m; (void)off; (void)size; (void)flags; *p = &mapped; return 0; }
"""
        harness += selector.group() if selector else ""
        harness += "\n" + buffer.group()
        harness += r"""
static int make_image(struct gpu *g)
{
   const char *name = "vt";
   VkImage image = 1;
""" + image.group() + r"""
   return 0;
}
static int make_ring_image(struct gpu *g)
{
   VkImage img = 1;
""" + ring.group() + r"""
   return 0;
}
int main(void)
{
   struct gpu g = {
      .mem_host = 0, .mem_local = 0,
      .memory = {
         .memoryTypeCount = 4,
         .memoryTypes = {
            {VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT | VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT |
             VK_MEMORY_PROPERTY_HOST_COHERENT_BIT},
            {VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT | VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT |
             VK_MEMORY_PROPERTY_HOST_COHERENT_BIT},
            {VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT},
            {VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT},
         },
      },
      .CreateBuffer = create_buffer,
      .GetBufferMemoryRequirements = requirements,
      .GetImageMemoryRequirements = requirements,
      .AllocateMemory = allocate,
      .BindBufferMemory = bind_memory,
      .BindImageMemory = bind_memory,
      .MapMemory = map_memory,
   };
   struct buf b;
   allowed = 1u << 1;
   if (TEST_RESOURCE) {
      int (*make_resource)(struct gpu *) =
         TEST_RESOURCE == 1 ? make_image : make_ring_image;
      assert(make_resource(&g) == 0 && selected == 1);
      allowed = (1u << 2) | (1u << 3);
      assert(make_resource(&g) == 0 && selected == 3);
      allowed = 1u << 2;
      assert(make_resource(&g) == 0 && selected == 2);
      allowed = 0;
      uint32_t before = allocations;
      assert(make_resource(&g) != 0 && allocations == before);
      g.memory.memoryTypeCount = 32;
      g.memory.memoryTypes[31].propertyFlags = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;
      allowed = 1u << 31;
      assert(make_resource(&g) == 0 && selected == 31);
   } else {
      assert(make_buf(&g, 4, 0, 1, &b) == 0 && selected == 1);
      allowed = 1u << 2;
      uint32_t before = allocations;
      assert(make_buf(&g, 4, 0, 1, &b) != 0 && allocations == before);
      assert(make_buf(&g, 4, 0, 0, &b) == 0 && selected == 2);
      allowed = (1u << 2) | (1u << 3);
      assert(make_buf(&g, 4, 0, 0, &b) == 0 && selected == 3);
      g.memory.memoryTypeCount = 32;
      g.memory.memoryTypes[31].propertyFlags = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT |
                                               VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
      allowed = 1u << 31;
      assert(make_buf(&g, 4, 0, 1, &b) == 0 && selected == 31);
   }
   return 0;
}
"""
        for resource, kind in (("vt-image", 1), ("ring-image", 2), ("buffer", 0)):
            with self.subTest(resource=resource):
                run_c(harness.replace("TEST_RESOURCE", str(kind)))

    def test_sync_file_waiter_lifetime_across_payload_transitions(self):
        source = (MESA / "src/panfrost/vulkan/panvk_physical_device.c").read_text()
        names = (
            "kbase_sync_file_waiter_free", "kbase_cpu_sync_signal",
            "kbase_cpu_sync_reset", "panvk_kbase_sync_set_pending",
            "kbase_cpu_sync_wait_one", "kbase_cpu_sync_move",
        )
        functions = []
        for name in names:
            match = re.search(
                r"(?:static )?(?:void|VkResult)\n" + name
                + r"\([^)]*\)\n\{.*?\n\}", source, re.DOTALL,
            )
            self.assertIsNotNone(match, name)
            functions.append(match.group())
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#define UNUSED __attribute__((unused))
#define PANVK_KBASE_SYNC_TARGET_COUNT 3
#define VK_SUCCESS 0
#define VK_TIMEOUT 2
#define VK_ERROR_UNKNOWN -13
#define VK_SYNC_WAIT_PENDING 1
#define thrd_success 0
#define thrd_timedout 1
#define vk_errorf(device, error, ...) (error)
#define container_of(p, type, member) \
   ((type *)((char *)(p) - offsetof(type, member)))
typedef int VkResult;
typedef VkResult (*panvk_kbase_sync_wait_func)(void *, const uint64_t *, uint64_t);
enum vk_sync_wait_flags { WAIT_FLAGS_NONE = 0 };
enum { KBASE_CPU_SYNC_RESET, KBASE_CPU_SYNC_PENDING, KBASE_CPU_SYNC_WAITING,
       KBASE_CPU_SYNC_SIGNALED, KBASE_CPU_SYNC_FAILED };
struct vk_device { int unused; };
struct vk_sync_type { int (*wait_many)(void); };
struct vk_sync { const struct vk_sync_type *type; };
struct kbase_cpu_sync {
   struct vk_sync sync;
   int mutex, cond, state;
   VkResult result;
   void *pending_data;
   panvk_kbase_sync_wait_func pending_wait;
   uint64_t targets[3], target_addrs[3];
};
struct kbase_sync_file_waiter { int fd; };
static unsigned closes, frees;
static VkResult wait_result;
static int tracked_close(int fd) { assert(fd >= 0); closes++; return 0; }
static void tracked_free(void *p) { assert(p); frees++; free(p); }
#define close tracked_close
#define free tracked_free
static void mtx_lock(int *m) { assert(!*m); *m = 1; }
static void mtx_unlock(int *m) { assert(*m); *m = 0; }
static void u_cnd_monotonic_broadcast(int *c) { (void)c; }
static int u_cnd_monotonic_timedwait(int *c, int *m, struct timespec *t)
{ (void)c; (void)m; (void)t; return thrd_timedout; }
static void timespec_from_nsec(struct timespec *t, uint64_t ns)
{ t->tv_sec = ns / 1000000000; t->tv_nsec = ns % 1000000000; }
static int kbase_cpu_sync_wait_many(void) { return 0; }
static VkResult kbase_sync_file_wait_func(void *data, const uint64_t *targets,
                                          uint64_t timeout)
{
   (void)targets; (void)timeout;
   assert(((struct kbase_sync_file_waiter *)data)->fd >= 0);
   return wait_result;
}
static VkResult gpu_wait(void *data, const uint64_t *targets, uint64_t timeout)
{ (void)data; (void)targets; (void)timeout; return VK_SUCCESS; }
""" + "\n".join(functions) + r"""
static struct kbase_sync_file_waiter *new_waiter(int fd)
{
   struct kbase_sync_file_waiter *w = malloc(sizeof(*w));
   assert(w);
   w->fd = fd;
   return w;
}
static void pending_file(struct kbase_cpu_sync *ks, int fd)
{
   ks->state = KBASE_CPU_SYNC_PENDING;
   ks->pending_wait = kbase_sync_file_wait_func;
   ks->pending_data = new_waiter(fd);
}
int main(void)
{
   const struct vk_sync_type type = {kbase_cpu_sync_wait_many};
   struct kbase_cpu_sync a = {.sync.type = &type};
   struct kbase_cpu_sync b = {.sync.type = &type};
   uint64_t targets[3] = {1, 0, 0};
   int gpu_owner;

   pending_file(&a, 10);
   assert(kbase_cpu_sync_reset(NULL, &a.sync) == VK_SUCCESS);
   assert(closes == 1 && frees == 1 && a.state == KBASE_CPU_SYNC_RESET);
   assert(kbase_cpu_sync_reset(NULL, &a.sync) == VK_SUCCESS);
   assert(closes == 1 && frees == 1);

   pending_file(&a, 11);
   assert(kbase_cpu_sync_signal(NULL, &a.sync, 0) == VK_SUCCESS);
   assert(closes == 2 && frees == 2 && a.state == KBASE_CPU_SYNC_SIGNALED);
   pending_file(&a, 12);
   panvk_kbase_sync_set_pending(&a.sync, &gpu_owner, gpu_wait, targets, NULL);
   assert(closes == 3 && frees == 3 && a.pending_data == &gpu_owner);
   assert(kbase_cpu_sync_reset(NULL, &a.sync) == VK_SUCCESS);
   assert(closes == 3 && frees == 3);

   pending_file(&a, 13);
   wait_result = VK_TIMEOUT;
   assert(kbase_cpu_sync_wait_one(NULL, &a, WAIT_FLAGS_NONE, 5) == VK_TIMEOUT);
   assert(closes == 3 && frees == 3 && a.state == KBASE_CPU_SYNC_PENDING);
   wait_result = VK_SUCCESS;
   assert(kbase_cpu_sync_wait_one(NULL, &a, WAIT_FLAGS_NONE, 5) == VK_SUCCESS);
   assert(closes == 4 && frees == 4 && a.state == KBASE_CPU_SYNC_SIGNALED);

   pending_file(&a, 14);
   wait_result = -5;
   assert(kbase_cpu_sync_wait_one(NULL, &a, WAIT_FLAGS_NONE, 5) == -5);
   assert(closes == 5 && frees == 5 && a.state == KBASE_CPU_SYNC_FAILED);
   assert(kbase_cpu_sync_wait_one(NULL, &a, WAIT_FLAGS_NONE, 5) == -5);

   pending_file(&a, 15);
   pending_file(&b, 16);
   void *moved = a.pending_data;
   assert(kbase_cpu_sync_move(NULL, &b.sync, &a.sync) == VK_SUCCESS);
   assert(closes == 6 && frees == 6 && a.state == KBASE_CPU_SYNC_RESET &&
          b.pending_data == moved);
   assert(kbase_cpu_sync_reset(NULL, &b.sync) == VK_SUCCESS);
   assert(closes == 7 && frees == 7);
   kbase_sync_file_waiter_free(&b);
   assert(closes == 7 && frees == 7);
   return 0;
}
""")

    def test_peek_rejects_non_gpu_payloads_and_copies_targets(self):
        source = (MESA / "src/panfrost/vulkan/panvk_physical_device.c").read_text()
        match = re.search(
            r"bool\npanvk_kbase_sync_peek_addrs\(.*?\n\}", source, re.DOTALL,
        )
        self.assertIsNotNone(match, "address-based sync peek is missing")
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#define PANVK_KBASE_SYNC_TARGET_COUNT 3
#define container_of(p, type, member) \
   ((type *)((char *)(p) - offsetof(type, member)))
struct vk_sync_type { int (*wait_many)(void); };
struct vk_sync { const struct vk_sync_type *type; };
enum { KBASE_CPU_SYNC_SIGNALED, KBASE_CPU_SYNC_PENDING,
       KBASE_CPU_SYNC_WAITING, KBASE_CPU_SYNC_RESET };
struct kbase_cpu_sync {
   struct vk_sync sync;
   int mutex, state;
   void *pending_data;
   int (*pending_wait)(void);
   uint64_t targets[3], target_addrs[3];
};
static int kbase_cpu_sync_wait_many(void) { return 0; }
static int kbase_sync_file_wait_func(void) { return 0; }
static int other_wait(void) { return 0; }
static void mtx_lock(int *m) { assert(!*m); *m = 1; }
static void mtx_unlock(int *m) { assert(*m); *m = 0; }
""" + match.group() + r"""
int main(void)
{
   const struct vk_sync_type good = {kbase_cpu_sync_wait_many};
   const struct vk_sync_type other = {other_wait};
   struct kbase_cpu_sync ks = {.sync.type = &good};
   uint64_t targets[3] = {9, 9, 9}, addrs[3] = {9, 9, 9};
   void *owner = (void *)1;

   ks.state = KBASE_CPU_SYNC_SIGNALED;
   assert(panvk_kbase_sync_peek_addrs(&ks.sync, &owner, targets, addrs));
   assert(!owner);
   for (unsigned i = 0; i < 3; i++)
      assert(!targets[i] && !addrs[i]);

   ks.state = KBASE_CPU_SYNC_PENDING;
   ks.pending_data = (void *)2;
   ks.pending_wait = other_wait;
   ks.targets[0] = 4;
   ks.target_addrs[0] = 0x1000;
   assert(panvk_kbase_sync_peek_addrs(&ks.sync, &owner, targets, addrs));
   assert(owner == (void *)2 && targets[0] == 4 && addrs[0] == 0x1000);
   ks.state = KBASE_CPU_SYNC_WAITING;
   assert(panvk_kbase_sync_peek_addrs(&ks.sync, &owner, targets, addrs));

   ks.pending_wait = kbase_sync_file_wait_func;
   assert(!panvk_kbase_sync_peek_addrs(&ks.sync, &owner, targets, addrs));
   ks.pending_wait = other_wait;
   ks.target_addrs[0] = 0;
   assert(!panvk_kbase_sync_peek_addrs(&ks.sync, &owner, targets, addrs));
   ks.pending_data = NULL;
   assert(!panvk_kbase_sync_peek_addrs(&ks.sync, &owner, targets, addrs));
   ks.state = KBASE_CPU_SYNC_RESET;
   assert(!panvk_kbase_sync_peek_addrs(&ks.sync, &owner, targets, addrs));
   ks.sync.type = &other;
   assert(!panvk_kbase_sync_peek_addrs(&ks.sync, &owner, targets, addrs));
   assert(!ks.mutex);
   return 0;
}
""")

    def test_cross_queue_waits_are_transactional_and_fall_back_to_cpu(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_gpu_queue.c").read_text()
        start = source.find("   bool has_gpu_work = false;")
        self.assertGreaterEqual(start, 0, "cross-queue GPU wait staging is missing")
        end = source.index("   reset_trace_bufs(queue);", start)
        implementation = source[start:end]
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define PANVK_SUBQUEUE_COUNT 3
#define PANVK_KBASE_SYNC_TARGET_COUNT 3
#define PANVK_KBASE_MAX_GPU_WAITS 6
#define VK_SUCCESS 0
#define VK_SYNC_WAIT_COMPLETE 1
#define MAX2(a, b) ((a) > (b) ? (a) : (b))
typedef int VkResult;
struct panvk_kbase_gpu_wait { uint64_t addr, seqno; };
struct seqno_cell { uint64_t seqno; };
struct panvk_gpu_queue {
   struct panvk_kbase_gpu_wait kbase_gpu_waits[3][6];
   uint32_t kbase_gpu_wait_count[3];
   struct seqno_cell cells[3];
   uint64_t addrs[3];
};
struct panvk_device { int vk; };
struct vk_sync {
   bool known;
   void *owner;
   uint64_t targets[3], addrs[3];
};
struct vk_sync_wait { struct vk_sync *sync; uint64_t wait_value; };
struct vk_queue_submit { uint32_t wait_count; struct vk_sync_wait *waits; };
struct qsubmit { uint32_t stream_size; };
struct panvk_queue_submit {
   struct panvk_device *dev;
   struct panvk_gpu_queue *queue;
   uint32_t qsubmit_count;
   struct qsubmit *qsubmits;
};
static bool disabled;
static int cpu_waits, cpu_result;
static bool kbase_gpu_waits_disabled(void) { return disabled; }
static bool panvk_kbase_sync_peek_addrs(struct vk_sync *sync, void **owner,
                                         uint64_t *targets, uint64_t *addrs)
{
   if (!sync->known) return false;
   *owner = sync->owner;
   memcpy(targets, sync->targets, sizeof(sync->targets));
   memcpy(addrs, sync->addrs, sizeof(sync->addrs));
   return true;
}
static struct seqno_cell *
kbase_subqueue_seqno_cell(struct panvk_gpu_queue *queue, unsigned i)
{ return &queue->cells[i]; }
static uint64_t
kbase_subqueue_seqno_dev_addr(struct panvk_gpu_queue *queue, unsigned i)
{ return queue->addrs[i]; }
static VkResult vk_sync_wait(int *device, struct vk_sync *sync, uint64_t value,
                             int flags, uint64_t timeout)
{
   (void)device; (void)sync; (void)value; (void)flags; (void)timeout;
   cpu_waits++;
   return cpu_result;
}
static VkResult process(struct panvk_queue_submit *submit,
                        const struct vk_queue_submit *vk_submit)
{
   struct panvk_device *dev = submit->dev;
   struct panvk_gpu_queue *queue = submit->queue;
   VkResult result;
""" + implementation + r"""
   return VK_SUCCESS;
}
int main(void)
{
   struct panvk_device dev = {0};
   struct panvk_gpu_queue queue = {.addrs = {100, 200, 300}};
   struct panvk_gpu_queue owner = {.addrs = {1000, 2000, 3000},
                                   .cells = {{9}, {7}, {0}}};
   struct vk_sync sync = {.known = true, .owner = &owner,
                          .targets = {10, 7, 0}, .addrs = {1000, 2000, 0}};
   struct vk_sync_wait wait = {.sync = &sync};
   struct vk_queue_submit vk_submit = {.wait_count = 1, .waits = &wait};
   struct qsubmit work = {.stream_size = 1};
   struct panvk_queue_submit submit = {&dev, &queue, 1, &work};

   assert(process(&submit, &vk_submit) == VK_SUCCESS && !cpu_waits);
   for (unsigned i = 0; i < 3; i++) {
      assert(queue.kbase_gpu_wait_count[i] == 1);
      assert(queue.kbase_gpu_waits[i][0].addr == 1000);
      assert(queue.kbase_gpu_waits[i][0].seqno == 10);
   }
   sync.targets[0] = 15;
   assert(process(&submit, &vk_submit) == VK_SUCCESS && !cpu_waits);
   for (unsigned i = 0; i < 3; i++)
      assert(queue.kbase_gpu_wait_count[i] == 1 &&
             queue.kbase_gpu_waits[i][0].seqno == 15);

   queue = (struct panvk_gpu_queue){.addrs = {100, 200, 300},
                                    .cells = {{1}, {0}, {0}}};
   sync = (struct vk_sync){.known = true, .owner = &queue,
                           .targets = {10, 0, 0}, .addrs = {100, 0, 0}};
   assert(process(&submit, &vk_submit) == VK_SUCCESS && !cpu_waits);
   assert(!queue.kbase_gpu_wait_count[0] &&
          queue.kbase_gpu_wait_count[1] == 1 &&
          queue.kbase_gpu_wait_count[2] == 1);

   queue = (struct panvk_gpu_queue){.addrs = {100, 200, 300}};
   sync = (struct vk_sync){.known = true, .owner = &owner,
                           .targets = {10, 3, 0}, .addrs = {1000, 0, 0}};
   struct panvk_gpu_queue before = queue;
   assert(process(&submit, &vk_submit) == VK_SUCCESS && cpu_waits == 1);
   assert(!memcmp(&queue, &before, sizeof(queue)));

   sync.targets[1] = 0;
   queue.kbase_gpu_wait_count[1] = PANVK_KBASE_MAX_GPU_WAITS;
   for (unsigned i = 0; i < PANVK_KBASE_MAX_GPU_WAITS; i++)
      queue.kbase_gpu_waits[1][i] = (struct panvk_kbase_gpu_wait){5000 + i, 1};
   before = queue;
   cpu_result = -7;
   assert(process(&submit, &vk_submit) == -7 && cpu_waits == 2);
   assert(!memcmp(&queue, &before, sizeof(queue)));

   queue = (struct panvk_gpu_queue){.addrs = {100, 200, 300}};
   cpu_result = 0;
   work.stream_size = 0;
   assert(process(&submit, &vk_submit) == VK_SUCCESS && cpu_waits == 3);
   assert(!queue.kbase_gpu_wait_count[0]);
   work.stream_size = 1;
   sync.known = false;
   assert(process(&submit, &vk_submit) == VK_SUCCESS && cpu_waits == 4);
   sync.known = true;
   wait.wait_value = 1;
   assert(process(&submit, &vk_submit) == VK_SUCCESS && cpu_waits == 5);
   wait.wait_value = 0;
   sync.owner = NULL;
   assert(process(&submit, &vk_submit) == VK_SUCCESS && cpu_waits == 5);
   return 0;
}
""")


    def test_shared_group_bindings_and_failure_cleanup(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_gpu_queue.c").read_text()
        functions = []
        for name in ("kbase_destroy_group", "kbase_create_group"):
            match = re.search(
                r"static (?:void|VkResult)\n" + name
                + r"\([^)]*\)\n\{.*?\n\}", source, re.DOTALL,
            )
            self.assertIsNotNone(match, name)
            functions.append(match.group())
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#define PANVK_SUBQUEUE_COUNT 3
#define KBASE_RINGBUF_SIZE 4096
#define PAN_KMOD_VM_MAP_AUTO_VA 0
#define PAN_KMOD_VM_OP_TYPE_MAP 1
#define PAN_KMOD_VM_OP_MODE_IMMEDIATE 2
#define VK_SUCCESS 0
#define VK_ERROR_INITIALIZATION_FAILED -1
#define VK_ERROR_OUT_OF_DEVICE_MEMORY -2
#define VK_ERROR_OUT_OF_HOST_MEMORY -3
#define panvk_errorf(dev, error, ...) (error)
#define mesa_logd(...) ((void)0)
typedef int VkResult;
struct pan_kmod_bo { unsigned index; bool live; };
struct pan_kmod_vm_op {
  int type;
  struct { uint64_t start, size; } va;
  struct { struct pan_kmod_bo *bo; uint64_t bo_offset; } map;
};
struct panvk_device {
  struct { void *dev, *vm; } kmod;
  struct { void *decode_ctx; } debug;
};
struct panvk_subqueue {
  struct {
     uint32_t group_handle;
     struct pan_kmod_bo *ringbuf_bo;
     void *ringbuf_cpu, *user_io;
     uint64_t ringbuf_dev, insert, emitted_jobs;
  } kbase;
};
struct panvk_gpu_queue {
  struct { struct { struct panvk_device *device; } base; } vk;
  uint32_t group_handle;
  struct panvk_subqueue subqueues[PANVK_SUBQUEUE_COUNT];
};
enum { NO_FAILURE, GROUP_FAILURE, ALLOC_FAILURE, CPU_MAP_FAILURE,
      GPU_MAP_FAILURE, BIND_FAILURE };
static int fail_stage, fail_index;
static unsigned streams, creates, destroys, allocated, released;
static unsigned bind_calls, bound, terminated;
static unsigned binding_group[3], binding_csi[3];
static struct pan_kmod_bo bos[3];
static struct panvk_device *to_panvk_device(struct panvk_device *dev)
{ return dev; }
static int kbase_kmod_csf_group_create(void *dev, unsigned minimum, uint32_t *id)
{
  (void)dev;
  assert(minimum == 1);
  creates++;
  if (fail_stage == GROUP_FAILURE)
     return -1;
  *id = 41 + creates;
  return 0;
}
static void kbase_kmod_csf_group_destroy(void *dev, uint32_t id)
{ (void)dev; assert(id == 42); destroys++; }
static struct pan_kmod_bo *pan_kmod_bo_alloc(void *dev, void *vm,
                                             size_t size, int flags)
{
  (void)dev; (void)vm; (void)flags;
  assert(size == KBASE_RINGBUF_SIZE);
  unsigned i = allocated++;
  assert(i < 3);
  if (fail_stage == ALLOC_FAILURE && (int)i == fail_index)
     return NULL;
  bos[i] = (struct pan_kmod_bo){i, true};
  return &bos[i];
}
static void pan_kmod_bo_put(struct pan_kmod_bo *bo)
{
  if (bo) { assert(bo->live); bo->live = false; released++; }
}
static void *pan_kmod_bo_mmap(struct pan_kmod_bo *bo, int prot, int flags,
                             void *addr)
{
  (void)prot; (void)flags; (void)addr;
  if (fail_stage == CPU_MAP_FAILURE && (int)bo->index == fail_index)
     return MAP_FAILED;
  return bo;
}
static int pan_kmod_vm_bind(void *vm, int mode, struct pan_kmod_vm_op *op,
                           unsigned count)
{
  (void)vm; (void)mode; assert(count == 1);
  unsigned i = op->map.bo->index;
  if (fail_stage == GPU_MAP_FAILURE && (int)i == fail_index)
     return -1;
  op->va.start = (i + 1) * 4096;
  return 0;
}
static void pandecode_inject_mmap(void *ctx, uint64_t va, void *cpu,
                                size_t size, const char *name)
{ (void)ctx; (void)va; (void)cpu; (void)size; (void)name; }
static void *kbase_kmod_csf_queue_bind(void *dev, uint32_t group,
                                      uint32_t csi, uint64_t va, size_t size)
{
  (void)dev; assert(size == KBASE_RINGBUF_SIZE);
  unsigned i = (va / 4096) - 1;
  assert(i < 3);
  binding_group[bind_calls] = group;
  binding_csi[bind_calls++] = csi;
  if (csi >= streams ||
      (fail_stage == BIND_FAILURE && (int)i == fail_index))
     return NULL;
  bound++;
  return &bos[i];
}
static void kbase_kmod_csf_queue_term(void *dev, uint64_t va, void *io)
{
  (void)dev;
  unsigned i = (va / 4096) - 1;
  assert(i < 3 && io == &bos[i] && bos[i].live);
  terminated++;
}
""" + "\n".join(functions) + r"""
static void run(int stage, int index, unsigned capacity)
{
  struct panvk_device device = {0};
  struct panvk_gpu_queue queue = {.vk.base.device = &device};
  fail_stage = stage; fail_index = index; streams = capacity;
  creates = destroys = allocated = released = bind_calls = bound = terminated = 0;
  memset(bos, 0, sizeof(bos));
  VkResult result = kbase_create_group(&queue);
  assert(creates == 1);
  if (stage == NO_FAILURE && capacity >= 3) {
     assert(result == VK_SUCCESS && bind_calls == 3 && bound == 3);
     for (unsigned i = 0; i < 3; i++)
        assert(binding_group[i] == 42 && binding_csi[i] == i);
     kbase_destroy_group(&queue);
  } else {
     assert(result != VK_SUCCESS);
  }
  assert(destroys == (stage != GROUP_FAILURE));
  assert(released == allocated - (stage == ALLOC_FAILURE));
  assert(terminated == bound);
  for (unsigned i = 0; i < 3; i++)
     assert(!bos[i].live && !queue.subqueues[i].kbase.user_io);
}
int main(void)
{
  run(NO_FAILURE, 0, 3);
  run(GROUP_FAILURE, 0, 3);
  for (int stage = ALLOC_FAILURE; stage <= BIND_FAILURE; stage++)
     for (int i = 0; i < 3; i++)
        run(stage, i, 3);
  for (unsigned capacity = 0; capacity < 3; capacity++)
     run(NO_FAILURE, 0, capacity);
  return 0;
}
""")

    def test_render_pass_keeps_source_wait_for_other_subqueues(self):
        source_path = Path(os.environ.get(
            "PANVK_BARRIER_SOURCE",
            MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_buffer.c",
        ))
        source = source_path.read_text()
        functions = []
        for name in ("add_execution_dependency", "collect_cs_deps"):
            match = re.search(
                r"static void\n" + name + r"\([^)]*\)\n\{.*?\n\}",
                source, re.DOTALL,
            )
            self.assertIsNotNone(match, name)
            functions.append(match.group())
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#define PANVK_SUBQUEUE_COUNT 3
#define PANVK_SUBQUEUE_VERTEX_TILER 0
#define PANVK_SUBQUEUE_FRAGMENT 1
#define PANVK_SUBQUEUE_COMPUTE 2
#define BITFIELD_BIT(i) (1u << (i))
#define u_foreach_bit(i, mask) \
   for (unsigned i = 0; i < PANVK_SUBQUEUE_COUNT; i++) \
      if ((mask) & BITFIELD_BIT(i))
#define VK_DEPENDENCY_BY_REGION_BIT 1
#define VK_PIPELINE_STAGE_2_VERTEX_SHADER_BIT (1ull << 0)
#define VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT (1ull << 1)
#define VK_PIPELINE_STAGE_2_DRAW_INDIRECT_BIT (1ull << 2)
#define VK_PIPELINE_STAGE_2_VERTEX_INPUT_BIT (1ull << 3)
#define VK_PIPELINE_STAGE_2_VERTEX_ATTRIBUTE_INPUT_BIT (1ull << 4)
#define VK_PIPELINE_STAGE_2_INDEX_INPUT_BIT (1ull << 5)
#define VK_PIPELINE_STAGE_2_PRE_RASTERIZATION_SHADERS_BIT (1ull << 6)
#define VK_PIPELINE_STAGE_2_ALL_GRAPHICS_BIT (1ull << 7)
#define VK_PIPELINE_STAGE_2_GEOMETRY_SHADER_BIT (1ull << 8)
#define VK_PIPELINE_STAGE_2_TESSELLATION_CONTROL_SHADER_BIT (1ull << 9)
#define VK_PIPELINE_STAGE_2_TESSELLATION_EVALUATION_SHADER_BIT (1ull << 10)
#define VK_PIPELINE_STAGE_2_HOST_BIT (1ull << 11)
typedef uint64_t VkPipelineStageFlags2;
typedef struct { uint32_t dependencyFlags; } VkDependencyInfo;
struct panvk_cache_flush_info { int dummy; };
struct panvk_cs_deps {
   struct { uint32_t wait_sb_mask; struct panvk_cache_flush_info cache_flush; }
      src[3];
   struct { uint32_t wait_subqueue_mask; } dst[3];
   bool needs_fb_barrier;
};
struct panvk_sync_scope { uint64_t stages, access; };
struct panvk_device {
   bool gpu_prerast_wanted, gpu_prerast_tess_wanted;
   struct { struct { uint32_t all_iters_mask; } sb; } csf;
};
struct panvk_cmd_buffer {
   struct { struct { struct panvk_device *device; } base; } vk;
   struct { struct { struct { bool tiler; } render; } gfx; } state;
};
static struct panvk_device *to_panvk_device(struct panvk_device *dev)
{ return dev; }
static bool inherits_render_ctx(struct panvk_cmd_buffer *cmd)
{ (void)cmd; return false; }
static VkPipelineStageFlags2
panvk_get_subqueue_stages(struct panvk_device *dev, unsigned id)
{
   (void)dev;
   if (id == PANVK_SUBQUEUE_VERTEX_TILER)
      return VK_PIPELINE_STAGE_2_VERTEX_SHADER_BIT |
             VK_PIPELINE_STAGE_2_DRAW_INDIRECT_BIT;
   if (id == PANVK_SUBQUEUE_COMPUTE)
      return VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT;
   return 0;
}
static void collect_cache_flush_info(struct panvk_device *dev, unsigned id,
                                     struct panvk_cache_flush_info *flush,
                                     uint64_t src, uint64_t dst)
{ (void)dev; (void)id; (void)flush; (void)src; (void)dst; }
""" + "\n".join(functions) + r"""
int main(void)
{
   struct panvk_device dev = {
      .gpu_prerast_wanted = true, .csf.sb.all_iters_mask = 0xf0
   };
   struct panvk_cmd_buffer cmd = {
      .vk.base.device = &dev, .state.gfx.render.tiler = true
   };
   const VkDependencyInfo info = {0};
   const struct panvk_sync_scope vertex = {
      .stages = VK_PIPELINE_STAGE_2_VERTEX_SHADER_BIT
   };
   struct panvk_cs_deps deps = {0};
   collect_cs_deps(&cmd, &info, vertex, vertex, &deps);
   assert(deps.src[PANVK_SUBQUEUE_VERTEX_TILER].wait_sb_mask == 0xf0);
   assert(deps.dst[PANVK_SUBQUEUE_COMPUTE].wait_subqueue_mask &
          BITFIELD_BIT(PANVK_SUBQUEUE_VERTEX_TILER));

   dev.gpu_prerast_wanted = false;
   deps = (struct panvk_cs_deps){0};
   collect_cs_deps(&cmd, &info, vertex, vertex, &deps);
   assert(deps.src[PANVK_SUBQUEUE_VERTEX_TILER].wait_sb_mask == 0);
   assert(deps.dst[PANVK_SUBQUEUE_VERTEX_TILER].wait_subqueue_mask == 0);
   return 0;
}
""")

    def test_instrumented_signals_keep_the_requested_scope(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_instr.h").read_text()
        start = source.index("#define PANVK_INSTR_SYNC_OPS(")
        end = source.index("PANVK_INSTR_SYNC_OPS(64)", start)
        implementation = source[start:end + len("PANVK_INSTR_SYNC_OPS(64)")]
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#define panvk_per_arch(name) name
enum panvk_subqueue_id { QUEUE };
enum mali_cs_sync_scope { MALI_CS_SYNC_SCOPE_CSG, MALI_CS_SYNC_SCOPE_SYSTEM };
enum mali_cs_condition { CONDITION };
enum {
  PANVK_INSTR_WORK_TYPE_SYNC32_ADD, PANVK_INSTR_WORK_TYPE_SYNC64_ADD,
  PANVK_INSTR_WORK_TYPE_SYNC32_WAIT, PANVK_INSTR_WORK_TYPE_SYNC64_WAIT
};
struct cs_index { int value; };
struct cs_async_op { unsigned signal_slot; };
struct cs_builder { enum mali_cs_sync_scope scope; };
struct panvk_cmd_buffer { struct cs_builder builder; };
struct panvk_instr_end_args {
  struct { struct cs_index addr_regs, val_regs; enum mali_cs_condition cond; } sync;
};
static struct cs_builder *panvk_get_cs_builder(struct panvk_cmd_buffer *cmd,
                                               enum panvk_subqueue_id id)
{ (void)id; return &cmd->builder; }
static inline enum mali_cs_sync_scope
panvk_cs_signal_scope(struct panvk_cmd_buffer *cmd)
{ (void)cmd; return MALI_CS_SYNC_SCOPE_SYSTEM; }
static void panvk_instr_begin_work(enum panvk_subqueue_id id,
                                  struct panvk_cmd_buffer *cmd, int type)
{ (void)id; (void)cmd; (void)type; }
static void panvk_instr_end_work_async(enum panvk_subqueue_id id,
                                      struct panvk_cmd_buffer *cmd, int type,
                                      const struct panvk_instr_end_args *args,
                                      struct cs_async_op op)
{ (void)id; (void)cmd; (void)type; (void)args; assert(op.signal_slot == 0); }
static void panvk_instr_end_work(enum panvk_subqueue_id id,
                                struct panvk_cmd_buffer *cmd, int type,
                                const struct panvk_instr_end_args *args)
{ (void)id; (void)cmd; (void)type; (void)args; }
#define DEFINE_SYNC(width) \
static void cs_sync##width##_add(struct cs_builder *b, bool error, \
                                enum mali_cs_sync_scope scope, \
                                struct cs_index val, struct cs_index addr, \
                                struct cs_async_op op) \
{ (void)error; (void)val; (void)addr; (void)op; b->scope = scope; } \
static void cs_sync##width##_wait(struct cs_builder *b, bool error, \
                                 enum mali_cs_condition cond, \
                                 struct cs_index val, struct cs_index addr) \
{ (void)b; (void)error; (void)cond; (void)val; (void)addr; }
DEFINE_SYNC(32)
DEFINE_SYNC(64)
""" + implementation + r"""
int main(void)
{
  struct panvk_cmd_buffer cmd = {0};
  struct cs_index value = {0};
  struct cs_async_op op = {.signal_slot = 2};
  panvk_instr_sync32_add(&cmd, QUEUE, true, MALI_CS_SYNC_SCOPE_CSG,
                         value, value, op);
  assert(cmd.builder.scope == MALI_CS_SYNC_SCOPE_CSG);
  panvk_instr_sync64_add(&cmd, QUEUE, true, MALI_CS_SYNC_SCOPE_CSG,
                         value, value, op);
  assert(cmd.builder.scope == MALI_CS_SYNC_SCOPE_CSG);
  panvk_instr_sync32_add(&cmd, QUEUE, true, MALI_CS_SYNC_SCOPE_SYSTEM,
                         value, value, op);
  assert(cmd.builder.scope == MALI_CS_SYNC_SCOPE_SYSTEM);
  panvk_instr_sync64_add(&cmd, QUEUE, true, MALI_CS_SYNC_SCOPE_SYSTEM,
                         value, value, op);
  assert(cmd.builder.scope == MALI_CS_SYNC_SCOPE_SYSTEM);
  return 0;
}
""")


if __name__ == "__main__":
    unittest.main()
