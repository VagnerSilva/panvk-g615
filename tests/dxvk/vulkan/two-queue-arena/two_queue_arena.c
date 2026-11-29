/* Two-queue gpu_prerast arena test.
 *
 * Geometry-shader draws take the device-level gpu_prerast arena. Each queue
 * renders a distinct 8x8 grid of cells (one GS draw per cell, repeated) into
 * its own image while the other queue does the same concurrently; an arena
 * used by both executions at once mixes their geometry or colors.
 *
 *   usage: two_queue_arena <icd> [one|two|plain|alt|sec] [iterations]
 *   plain: two queues without the GS, so no gpu_prerast arena is used.
 *   alt: two queues, but each submit is waited under one shared lock, so
 *   the queues never overlap on the GPU.
 *     one: control, both threads submit to queue 0 (externally serialized)
 *     two: thread q submits to queue q
 *     sec: two queues; each primary executes the same SIMULTANEOUS_USE
 *     secondary holding every GS draw, rendering lane 0's grid into its own
 *     image, so the arena use is only visible through the secondary.
 */
#define _GNU_SOURCE
#include "../dx7_harness.h"
#include "../geometry/geometry_spv.h"
#include <pthread.h>

#define CELLS 8
#define DRAWS (CELLS * CELLS)
#define REPEAT 8
#define VERTS 6

static float prio2[2] = {1.0f, 1.0f};
static VkDeviceQueueCreateInfo qci2;

static void
two_queues(struct dx7 *t, VkDeviceCreateInfo *dci)
{
   (void)t;
   qci2 = dci->pQueueCreateInfos[0];
   qci2.queueCount = 2;
   qci2.pQueuePriorities = prio2;
   dci->pQueueCreateInfos = &qci2;
}

struct lane {
   struct dx7 *t;
   VkQueue queue;
   pthread_mutex_t *queue_lock;
   VkCommandBuffer cmd;
   VkCommandBuffer sec;
   VkFence fence;
   VkImage img;
   VkFramebuffer fb;
   VkBuffer rbuf;
   uint8_t *px;
   int index;
   int draw_lane;
   int iterations;
   int done;
   pthread_barrier_t *start;
   int bad;
   int serial;
   VkResult result;
   const char *stage;
};

static uint8_t
cell_red(int lane, int cell)
{
   return (uint8_t)(2 * cell + 2 + lane);
}

static void
make_target(struct dx7 *t, struct lane *l)
{
   VkImageCreateInfo ici = {.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO,
                            .imageType = VK_IMAGE_TYPE_2D,
                            .format = VK_FORMAT_R8G8B8A8_UNORM,
                            .extent = {RT_W, RT_H, 1},
                            .mipLevels = 1,
                            .arrayLayers = 1,
                            .samples = VK_SAMPLE_COUNT_1_BIT,
                            .tiling = VK_IMAGE_TILING_OPTIMAL,
                            .usage = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT |
                                     VK_IMAGE_USAGE_TRANSFER_SRC_BIT};
   CK(vkCreateImage(t->dev, &ici, NULL, &l->img), "LaneImage");
   VkMemoryRequirements mr;
   vkGetImageMemoryRequirements(t->dev, l->img, &mr);
   uint32_t mi = 0;
   while (!(mr.memoryTypeBits & (1u << mi)))
      mi++;
   VkMemoryAllocateInfo mai = {.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,
                               .allocationSize = mr.size,
                               .memoryTypeIndex = mi};
   VkDeviceMemory mem;
   CK(vkAllocateMemory(t->dev, &mai, NULL, &mem), "LaneImgMem");
   CK(vkBindImageMemory(t->dev, l->img, mem, 0), "LaneImgBind");
   VkImageViewCreateInfo vci = {
      .sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO,
      .image = l->img,
      .viewType = VK_IMAGE_VIEW_TYPE_2D,
      .format = VK_FORMAT_R8G8B8A8_UNORM,
      .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}};
   VkImageView view;
   CK(vkCreateImageView(t->dev, &vci, NULL, &view), "LaneView");
   VkFramebufferCreateInfo fci = {.sType = VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO,
                                  .renderPass = t->rp,
                                  .attachmentCount = 1,
                                  .pAttachments = &view,
                                  .width = RT_W,
                                  .height = RT_H,
                                  .layers = 1};
   CK(vkCreateFramebuffer(t->dev, &fci, NULL, &l->fb), "LaneFB");
   VkDeviceMemory rmem;
   dx7_buffer(t, RT_W * RT_H * 4, VK_BUFFER_USAGE_TRANSFER_DST_BIT, NULL,
              &l->rbuf, &rmem);
   CK(vkMapMemory(t->dev, rmem, 0, RT_W * RT_H * 4, 0, (void **)&l->px),
      "LaneMap");
   VkFenceCreateInfo fence = {.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
   CK(vkCreateFence(t->dev, &fence, NULL, &l->fence), "LaneFence");
}

static void
record_draws(VkCommandBuffer cmd, VkPipeline pipe, VkBuffer vbuf, int lane)
{
   vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, pipe);
   VkDeviceSize off = 0;
   vkCmdBindVertexBuffers(cmd, 0, 1, &vbuf, &off);
   for (int r = 0; r < REPEAT; r++)
      for (int c = 0; c < DRAWS; c++)
         vkCmdDraw(cmd, VERTS, 1, (lane * DRAWS + c) * VERTS, 0);
}

static VkCommandBuffer
record_secondary(struct dx7 *t, VkCommandPool pool, VkPipeline pipe,
                 VkBuffer vbuf)
{
   VkCommandBufferAllocateInfo ai = {
      .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,
      .commandPool = pool,
      .level = VK_COMMAND_BUFFER_LEVEL_SECONDARY,
      .commandBufferCount = 1};
   VkCommandBuffer sec;
   CK(vkAllocateCommandBuffers(t->dev, &ai, &sec), "SecCmd");
   VkCommandBufferInheritanceInfo inh = {
      .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_INHERITANCE_INFO,
      .renderPass = t->rp};
   VkCommandBufferBeginInfo bi = {
      .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,
      .flags = VK_COMMAND_BUFFER_USAGE_SIMULTANEOUS_USE_BIT |
               VK_COMMAND_BUFFER_USAGE_RENDER_PASS_CONTINUE_BIT,
      .pInheritanceInfo = &inh};
   CK(vkBeginCommandBuffer(sec, &bi), "SecBegin");
   record_draws(sec, pipe, vbuf, 0);
   CK(vkEndCommandBuffer(sec), "SecEnd");
   return sec;
}

static void
record(struct dx7 *t, struct lane *l, VkCommandPool pool, VkPipeline pipe,
       VkBuffer vbuf)
{
   VkCommandBufferAllocateInfo ai = {
      .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,
      .commandPool = pool,
      .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY,
      .commandBufferCount = 1};
   CK(vkAllocateCommandBuffers(t->dev, &ai, &l->cmd), "LaneCmd");
   VkCommandBufferBeginInfo bi = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
   CK(vkBeginCommandBuffer(l->cmd, &bi), "LaneBegin");
   VkClearValue clear = {{{0.0f, 0.0f, 0.0f, 1.0f}}};
   VkRenderPassBeginInfo rbi = {.sType = VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO,
                                .renderPass = t->rp,
                                .framebuffer = l->fb,
                                .renderArea = {{0, 0}, {RT_W, RT_H}},
                                .clearValueCount = 1,
                                .pClearValues = &clear};
   if (l->sec) {
      vkCmdBeginRenderPass(l->cmd, &rbi,
                           VK_SUBPASS_CONTENTS_SECONDARY_COMMAND_BUFFERS);
      vkCmdExecuteCommands(l->cmd, 1, &l->sec);
   } else {
      vkCmdBeginRenderPass(l->cmd, &rbi, VK_SUBPASS_CONTENTS_INLINE);
      record_draws(l->cmd, pipe, vbuf, l->draw_lane);
   }
   vkCmdEndRenderPass(l->cmd);
   VkImageMemoryBarrier rt = {.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,
                              .srcAccessMask = VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT,
                              .dstAccessMask = VK_ACCESS_TRANSFER_READ_BIT,
                              .oldLayout = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                              .newLayout = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                              .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                              .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                              .image = l->img,
                              .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT,
                                                   0, 1, 0, 1}};
   vkCmdPipelineBarrier(l->cmd, VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT,
                        VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, NULL, 0, NULL, 1,
                        &rt);
   VkBufferImageCopy copy = {
      .imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1},
      .imageExtent = {RT_W, RT_H, 1}};
   vkCmdCopyImageToBuffer(l->cmd, l->img, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                          l->rbuf, 1, &copy);
   VkMemoryBarrier host = {.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER,
                           .srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT,
                           .dstAccessMask = VK_ACCESS_HOST_READ_BIT};
   vkCmdPipelineBarrier(l->cmd, VK_PIPELINE_STAGE_TRANSFER_BIT,
                        VK_PIPELINE_STAGE_HOST_BIT, 0, 1, &host, 0, NULL, 0,
                        NULL);
   CK(vkEndCommandBuffer(l->cmd), "LaneEnd");
}

static int
verify(const struct lane *l)
{
   const int side = RT_W / CELLS;
   int bad = 0;

   for (int y = 0; y < RT_H; y++) {
      for (int x = 0; x < RT_W; x++) {
         const uint8_t *p = l->px + (y * RT_W + x) * 4;
         const uint8_t red = cell_red(l->draw_lane, (y / side) * CELLS + x / side);
         if (abs((int)p[0] - red) > 1 || p[1] || p[2] || p[3] != 255) {
            if (!bad)
               printf("lane %d first bad px (%d,%d) = %u,%u,%u,%u want %u\n",
                      l->index, x, y, p[0], p[1], p[2], p[3], red);
            bad++;
         }
      }
   }
   return bad;
}

static void *
lane_main(void *data)
{
   struct lane *l = data;

   /* Both lanes reach every barrier, so one failing lane cannot block the
    * other; it only stops submitting. */
   for (int i = 0; i < l->iterations; i++) {
      pthread_barrier_wait(l->start);
      if (l->bad || l->result != VK_SUCCESS)
         continue;
      memset(l->px, 0x5a, RT_W * RT_H * 4);
      VkSubmitInfo si = {.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO,
                         .commandBufferCount = 1,
                         .pCommandBuffers = &l->cmd};
      pthread_mutex_lock(l->queue_lock);
      l->stage = "submit";
      l->result = vkQueueSubmit(l->queue, 1, &si, l->fence);
      if (!l->serial)
         pthread_mutex_unlock(l->queue_lock);
      if (l->result == VK_SUCCESS) {
         l->stage = "wait";
         l->result = vkWaitForFences(l->t->dev, 1, &l->fence, VK_TRUE,
                                     30ull * 1000 * 1000 * 1000);
      }
      if (l->result == VK_SUCCESS) {
         l->stage = "reset";
         l->result = vkResetFences(l->t->dev, 1, &l->fence);
      }
      if (l->serial)
         pthread_mutex_unlock(l->queue_lock);
      if (l->result == VK_SUCCESS) {
         l->bad = verify(l);
         l->done++;
      }
   }
   return NULL;
}

int
main(int argc, char **argv)
{
   if (argc < 2) {
      printf("usage: %s <icd> [one|two|plain|alt|sec] [iterations]\n",
             argv[0]);
      return 2;
   }
   const char *mode = argc < 3 ? "two" : argv[2];
   const int two = strcmp(mode, "one") != 0;
   const int gs = strcmp(mode, "plain") != 0;
   const int serial = strcmp(mode, "alt") == 0;
   const int use_sec = strcmp(mode, "sec") == 0;
   const int iterations = argc > 3 ? atoi(argv[3]) : 20;
   VkPhysicalDeviceFeatures want = {.geometryShader = VK_TRUE};
   struct dx7 t;

   dx7_device_hook = two_queues;
   dx7_init(&t, argv[1], &want);
   if (!t.feats.geometryShader) {
      printf("FAIL geometryShader unsupported\n");
      return 1;
   }

   VkQueue queues[2];
   queues[0] = t.queue;
   vkGetDeviceQueue(t.dev, qci2.queueFamilyIndex, 1, &queues[1]);

   static float verts[2 * DRAWS * VERTS * 4];
   const float step = 2.0f / CELLS;
   for (int lane = 0; lane < 2; lane++) {
      for (int c = 0; c < DRAWS; c++) {
         const float x0 = -1.0f + step * (c % CELLS);
         const float y0 = -1.0f + step * (c / CELLS);
         const float x1 = x0 + step, y1 = y0 + step;
         const float red = cell_red(lane, c) / 255.0f;
         const float quad[VERTS][2] = {{x0, y0}, {x1, y0}, {x0, y1},
                                       {x1, y0}, {x1, y1}, {x0, y1}};
         float *v = &verts[(lane * DRAWS + c) * VERTS * 4];
         for (int i = 0; i < VERTS; i++) {
            v[i * 4 + 0] = quad[i][0];
            v[i * 4 + 1] = quad[i][1];
            v[i * 4 + 2] = red;
            v[i * 4 + 3] = 1.0f;
         }
      }
   }
   VkBuffer vbuf;
   VkDeviceMemory vmem;
   dx7_buffer(&t, sizeof(verts), VK_BUFFER_USAGE_VERTEX_BUFFER_BIT, verts,
              &vbuf, &vmem);

   struct dx7_pipe_desc pd = {.vs = vs_geom, .vs_size = sizeof(vs_geom),
                              .fs = fs_geom, .fs_size = sizeof(fs_geom),
                              .gs = gs ? gs_mode0 : NULL,
                              .gs_size = gs ? sizeof(gs_mode0) : 0,
                              .topology = VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST,
                              .cull_mode = VK_CULL_MODE_NONE};
   VkPipeline pipe = dx7_pipeline(&t, &pd);

   VkCommandPoolCreateInfo pci = {.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
                                  .queueFamilyIndex = qci2.queueFamilyIndex};
   VkCommandPool pools[2];
   pthread_mutex_t locks[2] = {PTHREAD_MUTEX_INITIALIZER,
                               PTHREAD_MUTEX_INITIALIZER};
   pthread_barrier_t start;
   pthread_barrier_init(&start, NULL, 2);
   struct lane lanes[2];
   pthread_t threads[2];

   for (int i = 0; i < 2; i++) {
      lanes[i] = (struct lane){.t = &t,
                               .queue = queues[two ? i : 0],
                               .queue_lock = &locks[two && !serial ? i : 0],
                               .serial = serial,
                               .index = i,
                               .draw_lane = use_sec ? 0 : i,
                               .iterations = iterations,
                               .start = &start};
      CK(vkCreateCommandPool(t.dev, &pci, NULL, &pools[i]), "LanePool");
      if (use_sec)
         lanes[i].sec = i ? lanes[0].sec
                          : record_secondary(&t, pools[0], pipe, vbuf);
      make_target(&t, &lanes[i]);
      record(&t, &lanes[i], pools[i], pipe, vbuf);
   }
   printf("mode=%s iterations=%d draws_per_cmdbuf=%d\n", mode,
          iterations, REPEAT * DRAWS);
   for (int i = 0; i < 2; i++)
      pthread_create(&threads[i], NULL, lane_main, &lanes[i]);
   for (int i = 0; i < 2; i++)
      pthread_join(threads[i], NULL);

   int fail = 0;
   for (int i = 0; i < 2; i++) {
      printf("lane %d result=%d stage=%s done=%d bad=%d\n", i,
             lanes[i].result, lanes[i].stage ? lanes[i].stage : "-",
             lanes[i].done, lanes[i].bad);
      fail |= lanes[i].result != VK_SUCCESS || lanes[i].bad ||
              lanes[i].done != iterations;
   }
   printf("%s two_queue_arena mode=%s\n", fail ? "FAIL" : "PASS",
          mode);
   return fail;
}
