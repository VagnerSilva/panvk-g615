#define main two_queue_arena_application_main
#include "two_queue_arena.c"
#undef main

#include <assert.h>
#include <stdbool.h>
#include <stdatomic.h>

enum mock_mode {
   MOCK_PROGRESS,
   MOCK_BLOCK_SUBMIT,
   MOCK_BLOCK_FENCE,
   MOCK_EARLY_COMPLETION,
   MOCK_LATE_COMPLETION,
   MOCK_SUBMIT_ERROR,
   MOCK_BAD_PIXELS,
};

static enum mock_mode mode;
static atomic_bool event_set;
static atomic_int submit_count;
static unsigned status_queries;

static struct {
   bool expect_event;
   unsigned stage, waits, draws;
} record_trace;

static VkResult VKAPI_CALL
mock_allocate_cmd(VkDevice device, const VkCommandBufferAllocateInfo *info,
                  VkCommandBuffer *cmd)
{
   (void)device;
   assert(info->level == VK_COMMAND_BUFFER_LEVEL_PRIMARY);
   *cmd = (VkCommandBuffer)(uintptr_t)1;
   return VK_SUCCESS;
}

static VkResult VKAPI_CALL
mock_begin_cmd(VkCommandBuffer cmd, const VkCommandBufferBeginInfo *info)
{
   (void)cmd;
   (void)info;
   assert(record_trace.stage == 0);
   record_trace.stage = 1;
   return VK_SUCCESS;
}

static void VKAPI_CALL
mock_record_wait(VkCommandBuffer cmd, uint32_t count, const VkEvent *events,
                 VkPipelineStageFlags src, VkPipelineStageFlags dst,
                 uint32_t memory_count, const VkMemoryBarrier *memory,
                 uint32_t buffer_count, const VkBufferMemoryBarrier *buffers,
                 uint32_t image_count, const VkImageMemoryBarrier *images)
{
   (void)cmd; (void)memory; (void)buffers; (void)images;
   assert(record_trace.stage == 1 && record_trace.expect_event);
   assert(count == 1 && events[0] == (VkEvent)(uintptr_t)1);
   assert(src == VK_PIPELINE_STAGE_HOST_BIT &&
          dst == VK_PIPELINE_STAGE_ALL_COMMANDS_BIT);
   assert(memory_count == 0 && buffer_count == 0 && image_count == 0);
   record_trace.waits++;
   record_trace.stage = 2;
}

static void VKAPI_CALL
mock_begin_render(VkCommandBuffer cmd, const VkRenderPassBeginInfo *info,
                  VkSubpassContents contents)
{
   (void)cmd; (void)info;
   assert(record_trace.stage == (record_trace.expect_event ? 2u : 1u));
   assert(contents == VK_SUBPASS_CONTENTS_INLINE);
   record_trace.stage = 3;
}

static void VKAPI_CALL
mock_bind_pipeline(VkCommandBuffer cmd, VkPipelineBindPoint point,
                   VkPipeline pipeline)
{
   (void)cmd; (void)point; (void)pipeline;
}

static void VKAPI_CALL
mock_bind_vertex(VkCommandBuffer cmd, uint32_t first, uint32_t count,
                 const VkBuffer *buffers, const VkDeviceSize *offsets)
{
   (void)cmd; (void)first; (void)count; (void)buffers; (void)offsets;
}

static void VKAPI_CALL
mock_draw(VkCommandBuffer cmd, uint32_t vertices, uint32_t instances,
          uint32_t first_vertex, uint32_t first_instance)
{
   (void)cmd; (void)first_vertex; (void)first_instance;
   assert(record_trace.stage == 3 && vertices == VERTS && instances == 1);
   record_trace.draws++;
}

static void VKAPI_CALL
mock_end_render(VkCommandBuffer cmd)
{
   (void)cmd;
   assert(record_trace.stage == 3);
   record_trace.stage = 4;
}

static void VKAPI_CALL
mock_barrier(VkCommandBuffer cmd, VkPipelineStageFlags src,
             VkPipelineStageFlags dst, VkDependencyFlags dependencies,
             uint32_t memory_count, const VkMemoryBarrier *memory,
             uint32_t buffer_count, const VkBufferMemoryBarrier *buffers,
             uint32_t image_count, const VkImageMemoryBarrier *images)
{
   (void)cmd; (void)src; (void)dst; (void)dependencies;
   (void)memory_count; (void)memory; (void)buffer_count; (void)buffers;
   (void)image_count; (void)images;
   assert(record_trace.stage == 4);
}

static void VKAPI_CALL
mock_copy(VkCommandBuffer cmd, VkImage image, VkImageLayout layout,
          VkBuffer buffer, uint32_t count, const VkBufferImageCopy *regions)
{
   (void)cmd; (void)image; (void)layout; (void)buffer; (void)count; (void)regions;
   assert(record_trace.stage == 4);
}

static VkResult VKAPI_CALL
mock_end_cmd(VkCommandBuffer cmd)
{
   (void)cmd;
   assert(record_trace.stage == 4);
   record_trace.stage = 5;
   return VK_SUCCESS;
}

static void
check_record(bool with_event)
{
   struct dx7 t = {0};
   struct lane lane = {.wait_event = with_event ? (VkEvent)(uintptr_t)1 : 0,
                       .repeats = 1};
   record_trace.expect_event = with_event;
   record_trace.stage = record_trace.waits = record_trace.draws = 0;
   record(&t, &lane, VK_NULL_HANDLE, VK_NULL_HANDLE, VK_NULL_HANDLE);
   assert(record_trace.stage == 5);
   assert(record_trace.waits == (unsigned)with_event);
   assert(record_trace.draws == DRAWS);
}

static VkResult VKAPI_CALL
mock_submit(VkQueue queue, uint32_t count, const VkSubmitInfo *info,
            VkFence fence)
{
   (void)count;
   (void)info;
   (void)fence;
   atomic_fetch_add(&submit_count, 1);
   if (queue == (VkQueue)(uintptr_t)2 && mode == MOCK_BLOCK_SUBMIT) {
      const struct timespec pause = {.tv_nsec = 1000000};
      while (!atomic_load(&event_set))
         nanosleep(&pause, NULL);
   }
   if (queue == (VkQueue)(uintptr_t)2 && mode == MOCK_SUBMIT_ERROR)
      return VK_ERROR_DEVICE_LOST;
   return VK_SUCCESS;
}

static VkResult VKAPI_CALL
mock_fence_status(VkDevice device, VkFence fence)
{
   (void)device;
   (void)fence;
   bool complete = mode == MOCK_EARLY_COMPLETION ||
                   (mode == MOCK_LATE_COMPLETION && status_queries != 0);
   status_queries++;
   return complete ? VK_SUCCESS : VK_NOT_READY;
}

static VkResult VKAPI_CALL
mock_wait(VkDevice device, uint32_t count, const VkFence *fences,
          VkBool32 all, uint64_t timeout)
{
   (void)device;
   (void)count;
   (void)all;
   (void)timeout;
   if (fences[0] == (VkFence)(uintptr_t)2 && mode == MOCK_BLOCK_FENCE &&
       !atomic_load(&event_set))
      return VK_TIMEOUT;
   return VK_SUCCESS;
}

static VkResult VKAPI_CALL
mock_set_event(VkDevice device, VkEvent event)
{
   (void)device;
   (void)event;
   assert(!atomic_exchange(&event_set, true));
   return VK_SUCCESS;
}

static void
check(enum mock_mode test_mode, int expected, int expected_submits)
{
   static uint8_t pixels[2][RT_W * RT_H * 4];
   struct dx7 t = {.dev = (VkDevice)(uintptr_t)1};
   struct lane lanes[2] = {0};

   mode = test_mode;
   atomic_store(&event_set, false);
   atomic_store(&submit_count, 0);
   status_queries = 0;
   for (int i = 0; i < 2; i++) {
      lanes[i].t = &t;
      lanes[i].queue = (VkQueue)(uintptr_t)(i + 1);
      lanes[i].fence = (VkFence)(uintptr_t)(i + 1);
      lanes[i].px = pixels[i];
      lanes[i].index = lanes[i].draw_lane = i;
      for (int y = 0; y < RT_H; y++) {
         for (int x = 0; x < RT_W; x++) {
            uint8_t *p = pixels[i] + (y * RT_W + x) * 4;
            p[0] = cell_red(i, (y / (RT_H / CELLS)) * CELLS +
                                  x / (RT_W / CELLS));
            p[1] = p[2] = 0;
            p[3] = 255;
         }
      }
   }
   if (test_mode == MOCK_BAD_PIXELS)
      pixels[1][0] ^= 0x80;

   assert(run_host_progress(lanes, (VkEvent)(uintptr_t)1, 100000000) ==
          expected);
   assert(atomic_load(&event_set));
   assert(atomic_load(&submit_count) == expected_submits);
}

int
main(void)
{
   vkAllocateCommandBuffers = mock_allocate_cmd;
   vkBeginCommandBuffer = mock_begin_cmd;
   vkCmdWaitEvents = mock_record_wait;
   vkCmdBeginRenderPass = mock_begin_render;
   vkCmdBindPipeline = mock_bind_pipeline;
   vkCmdBindVertexBuffers = mock_bind_vertex;
   vkCmdDraw = mock_draw;
   vkCmdEndRenderPass = mock_end_render;
   vkCmdPipelineBarrier = mock_barrier;
   vkCmdCopyImageToBuffer = mock_copy;
   vkEndCommandBuffer = mock_end_cmd;
   vkQueueSubmit = mock_submit;
   vkGetFenceStatus = mock_fence_status;
   vkWaitForFences = mock_wait;
   vkSetEvent = mock_set_event;

   check_record(true);
   check_record(false);
   check(MOCK_PROGRESS, 0, 2);
   check(MOCK_BLOCK_SUBMIT, 1, 2);
   check(MOCK_BLOCK_FENCE, 1, 2);
   check(MOCK_EARLY_COMPLETION, 1, 1);
   check(MOCK_LATE_COMPLETION, 1, 2);
   check(MOCK_SUBMIT_ERROR, 1, 2);
   check(MOCK_BAD_PIXELS, 1, 2);
   puts("PASS host-event progress mock cases=7 record=2");
   return 0;
}
