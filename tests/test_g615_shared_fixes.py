import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MESA = Path(os.environ.get("PANVK_MESA_SOURCE", ROOT / "work/mesa")).resolve()


def run_c(source):
    with tempfile.TemporaryDirectory(prefix="panvk-g615-shared-") as temp:
        code = Path(temp) / "test.c"
        binary = Path(temp) / "test"
        code.write_text(source)
        result = subprocess.run(
            [os.environ.get("CC", "cc"), "-std=gnu11", "-Wall", "-Werror",
             "-pthread", "-DHAVE_PTHREAD", "-DHAVE_THRD_CREATE",
             "-DHAVE_STRUCT_TIMESPEC",
             "-I", str(MESA / "src"), "-I", str(MESA / "include"),
             str(code), "-o", str(binary)], capture_output=True, text=True)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)
        subprocess.run([str(binary)], check=True, timeout=30)


class G615SharedFixTests(unittest.TestCase):
    def test_constant_gs_viewport_bypass_requires_complete_proof(self):
        header = (MESA / "src/panfrost/vulkan/panvk_gpu_prerast.h").read_text()
        shader = (MESA / "src/panfrost/vulkan/panvk_vX_shader.c").read_text()
        draw_header = (MESA / "src/panfrost/vulkan/panvk_cmd_draw.h").read_text()
        draw = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        helper = shader[
            shader.index("panvk_gs_constant_viewport_index("):
            shader.index("struct panvk_lower_sysvals_context")
        ]
        gs_fixup = shader[
            shader.index("panvk_fixup_gs_passthrough("):
            shader.index("return pt;", shader.index(
                "panvk_fixup_gs_passthrough("
            ))
        ]
        draw_generated = draw[
            draw.index("\ngpu_prerast_draw_generated("):
            draw.index("\ngpu_prerast_tess_max_patches(")
        ]
        vp_prepare = draw[
            draw.index("\ngpu_prerast_vp_prepare("):
            draw.index("\ngpu_prerast_tess(")
        ]

        self.assertIn("bool constant_viewport_index;", header)
        self.assertIn("uint32_t viewport_index;", header)
        self.assertIn("if (block_count != 1 || "
                      "nir->info.gs.active_stream_mask != 1)", helper)
        self.assertIn("(sem.gs_streams & 0x3) != 0", helper)
        self.assertIn("!nir_src_is_const(intr->src[0])", helper)
        self.assertIn("nir_intrinsic_write_mask(intr) != 1", helper)
        self.assertIn("nir_intrinsic_stream_id(intr) != 0 || !have_value",
                      helper)
        self.assertIn("if (emitted && current != constant)", helper)
        self.assertIn("emitted = true;\n         have_value = false;", helper)
        self.assertIn("if (!gsi->constant_viewport_index ||", draw)
        self.assertIn("gsi->viewport_index != 0 || gsi->xfb", draw)
        self.assertIn(
            "return gs->gpu_prerast.gs.scissor_clip_loc ? gs : NULL;",
            draw_header,
        )
        self.assertIn("panvk_prerast_viewport_shader(&cmdbuf->state.gfx)",
                      vp_prepare)
        self.assertIn("if (!vps)", vp_prepare)
        self.assertIn("if (vps && (gs || poly_mode == "
                      "PANVK_GPU_PRERAST_POLY_NONE))", draw_generated)
        self.assertIn("gpu_prerast_launch_vp_runs(", draw_generated)
        self.assertIn("if (gs->outputs_written & VARYING_BIT_VIEWPORT)", gs_fixup)
        self.assertIn("panvk_vp_index_copy(&b, vp, pt->num_outputs)",
                      gs_fixup)

    def test_panvk_keeps_android_needed_for_weak_surface_symbols(self):
        meson = (MESA / "src/panfrost/vulkan/meson.build").read_text()
        link_block = meson[
            meson.index("panvk_link_args = ["):
            meson.index("# TODO: Re-enable the symbol check")
        ]
        self.assertIn("'-Wl,--no-as-needed'", link_block)
        self.assertIn("'-l:libandroid.so'", link_block)
        self.assertIn("'-Wl,--as-needed'", link_block)

    def test_cancelled_destroy_job_stops_and_unrefs_worker(self):
        wsi = (MESA / "src/panfrost/vulkan/panvk_wsi.c").read_text()
        enqueue = wsi[
            wsi.index("panvk_android_enqueue_surface_job("):
            wsi.index("panvk_android_swapchain_wait_for_present2(")
        ]
        queued_cancel = enqueue[
            enqueue.index("if (job->state == PANVK_ANDROID_JOB_QUEUED)"):
            enqueue.index("} else {")
        ]
        self.assertIn(
            "if (job->type == PANVK_ANDROID_SURFACE_JOB_DESTROY)",
            queued_cancel,
        )
        self.assertLess(
            queued_cancel.index("worker_stopping = true"),
            queued_cancel.index("u_cnd_monotonic_broadcast"),
        )
        run_c(r"""
#include <assert.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdlib.h>
struct tracker {
   pthread_mutex_t mutex;
   pthread_cond_t cond;
   bool worker_stopping;
   int refcount;
};
struct job {
   bool destroy;
};
static void *worker(void *data)
{
   struct tracker *tracker = data;
   pthread_mutex_lock(&tracker->mutex);
   while (!tracker->worker_stopping)
      pthread_cond_wait(&tracker->cond, &tracker->mutex);
   pthread_mutex_unlock(&tracker->mutex);
   pthread_mutex_lock(&tracker->mutex);
   tracker->refcount--;
   pthread_mutex_unlock(&tracker->mutex);
   return NULL;
}
int main(void)
{
   struct tracker tracker = {
      .mutex = PTHREAD_MUTEX_INITIALIZER,
      .cond = PTHREAD_COND_INITIALIZER,
      .refcount = 1,
   };
   struct job job = { .destroy = true };
   pthread_t thread;
   assert(pthread_create(&thread, NULL, worker, &tracker) == 0);
   pthread_mutex_lock(&tracker.mutex);
   if (job.destroy)
      tracker.worker_stopping = true;
   pthread_cond_broadcast(&tracker.cond);
   pthread_mutex_unlock(&tracker.mutex);
   assert(pthread_join(thread, NULL) == 0);
   assert(tracker.refcount == 0);
   return 0;
}
""")

    def test_release_thread_failure_does_not_reuse_predecessor(self):
        wsi = (MESA / "src/panfrost/vulkan/panvk_wsi.c").read_text()
        callback = wsi[
            wsi.index("panvk_android_present_complete("):
            wsi.index("panvk_android_surface_worker(")
        ]
        failure = callback[callback.index("if (pthread_result == 0)"):]
        self.assertIn("release_fence_thread_failed = true;", failure)
        self.assertIn("!release_fence_thread_failed &&", failure)
        self.assertIn(
            "release_fence_fd == -1",
            failure,
        )
        self.assertEqual(callback.count("close(release_context->fence_fd);"), 1)
        self.assertIn(
            "if (release_fence_fd >= 0 && !release_wait_started)",
            failure,
        )

    def test_async_release_failure_does_not_retain_swapchain_pointer(self):
        wsi = (MESA / "src/panfrost/vulkan/panvk_wsi.c").read_text()
        context = wsi[
            wsi.index("struct panvk_android_present_context {"):
            wsi.index("struct panvk_android_release_fence_context {")
        ]
        reconcile = wsi[
            wsi.index("panvk_android_remove_pending_context("):
            wsi.index("panvk_android_present_complete(")
        ]
        self.assertNotIn("panvk_android_swapchain *", context)
        self.assertNotIn("context->swapchain", reconcile)
        self.assertNotIn("previous_displayed_image_index", context)

    def test_panprobe_exercises_android_present_wait_v1_and_v2(self):
        source = (ROOT / "apps/panvk-test/app/src/main/cpp/swapchain.c").read_text()
        native = (ROOT / "apps/panvk-test/app/src/main/java/dev/zenithblue/panvktest/Native.kt").read_text()
        activity = (ROOT / "apps/panvk-test/app/src/main/java/dev/zenithblue/panvktest/MainActivity.kt").read_text()
        assert 'TestCase("swapchain_present_wait"' in activity
        assert "external fun swapchainTest(" in native
        assert "presentWaitMode: Boolean" in native
        assert "VkPresentIdKHR" in source
        assert "VkPresentId2KHR" in source
        assert "PFN_vkWaitForPresentKHR" in source
        assert "PFN_vkWaitForPresent2KHR" in source
        assert "PRESENT_WAIT_FRAMES 20" in source
        assert "PRESENT_WAIT_RAPID %d/%d" in source
        assert "PASS swapchain_present_wait" in source

    def test_panprobe_reports_present_wait_latency_distribution(self):
        source = (ROOT / "apps/panvk-test/app/src/main/cpp/swapchain.c").read_text()
        self.assertIn("struct latency_samples", source)
        self.assertIn("latency_add(", source)
        self.assertIn("latency_report(", source)
        self.assertIn("BENCH present_wait_latency", source)
        self.assertIn("queue_mean_ms", source)
        self.assertIn("queue_p50_ms", source)
        self.assertIn("queue_p90_ms", source)
        self.assertIn("queue_p99_ms", source)
        self.assertIn("wait_mean_ms", source)
        self.assertIn("wait_p50_ms", source)
        self.assertIn("wait_p90_ms", source)
        self.assertIn("wait_p99_ms", source)
        self.assertGreaterEqual(
            source.count('latency_report(c, "'),
            3,
            "v1, v2, and rapid phases need separate latency reports",
        )

    def test_android_present_wait_uses_surface_control_completion(self):
        source = (MESA / "src/panfrost/vulkan/panvk_vX_physical_device.c").read_text()
        wsi = (MESA / "src/panfrost/vulkan/panvk_wsi.c").read_text()
        common_wsi = (MESA / "src/vulkan/wsi/wsi_common.c").read_text()
        for symbol in (
            ".KHR_present_wait = panvk_wsi_present_wait_available(),",
            ".KHR_present_wait2 = panvk_wsi_present_wait_available(),",
            ".presentWait = panvk_wsi_present_wait_available(),",
            ".presentWait2 = panvk_wsi_present_wait_available(),",
        ):
            self.assertIn(symbol, source)
        self.assertIn("ASurfaceControl_createFromWindow", wsi)
        self.assertIn("ASurfaceTransaction_setBuffer", wsi)
        self.assertIn("ASurfaceTransaction_setOnComplete", wsi)
        self.assertIn("AHARDWAREBUFFER_USAGE_GPU_SAMPLED_IMAGE |", wsi)
        self.assertIn("AHARDWAREBUFFER_USAGE_COMPOSER_OVERLAY |", wsi)
        self.assertNotIn("ASurfaceControl_acquire", wsi)
        self.assertIn("panvk_android_surface_worker", wsi)
        self.assertIn("ASurfaceTransaction_apply(transaction);", wsi)
        self.assertIn("PANVK_ANDROID_SURFACE_JOB_PRESENT", wsi)
        self.assertIn("PANVK_ANDROID_SURFACE_JOB_DESTROY", wsi)
        self.assertIn("extern __attribute__((weak)) ASurfaceControl",
                      wsi)
        self.assertIn("panvk_android_surface_control_stub", wsi)
        self.assertIn("panvk_wsi_present_wait_available", wsi)
        self.assertIn("ASurfaceTransactionStats_getPreviousReleaseFenceFd",
                      wsi)
        self.assertIn("ANativeWindow_unlockAndPost", queue := wsi[
            wsi.index("panvk_android_swapchain_queue_present("):
            wsi.index("panvk_android_swapchain_destroy(")
        ])
        self.assertIn("pending_contexts++", wsi)
        self.assertIn("pending_tail->next = context", wsi)
        self.assertIn(
            "chain->base.wait_for_present = "
            "panvk_android_swapchain_wait_for_present2;",
            wsi,
        )
        callback = wsi[
            wsi.index("panvk_android_present_complete("):
            wsi.index("panvk_android_swapchain_wait_for_present2(")
        ]
        self.assertIn("u_cnd_monotonic_broadcast", callback)
        self.assertIn("ASurfaceTransactionStats_getPreviousReleaseFenceFd",
                      callback)
        self.assertIn("panvk_android_release_fence_thread", callback)
        self.assertIn("pthread_attr_setdetachstate", callback)
        self.assertIn("PTHREAD_CREATE_DETACHED", callback)
        self.assertNotIn("thrd_detach", callback)
        self.assertIn("context->released_ahb = NULL;", callback)
        self.assertNotIn("thrd_join(", callback)
        self.assertIn("close(release_fence_fd);", callback)
        release_wait = wsi[
            wsi.index("panvk_android_complete_release("):
            wsi.index("panvk_android_release_fence_thread(")
        ]
        self.assertIn("while (sync_wait(fence_fd, -1) != 0)", release_wait)
        self.assertIn("errno == EINTR", release_wait)
        self.assertIn("if (released && tracker->error == VK_SUCCESS)",
                      release_wait)
        self.assertIn("if (released && released_ahb)", release_wait)
        self.assertIn("return released;", release_wait)
        self.assertIn("retained_releases", callback)
        self.assertIn("release_context->fence_fd = -1;", callback)
        self.assertIn("context->fence_fd = -1;", callback)
        self.assertIn("pending_head->complete", callback)
        self.assertNotIn("panvk_android_complete_release(release_fence_fd,",
                         callback)
        self.assertNotIn("MAX2(tracker->completed_present_id", callback)
        self.assertIn("if (complete->present_id &&", callback)
        self.assertIn("complete->present_id > tracker->completed_present_id",
                      callback)
        acquire = wsi[
            wsi.index("panvk_android_swapchain_acquire_next_image("):
            wsi.index("panvk_android_swapchain_release_images(")
        ]
        self.assertIn("PANVK_ANDROID_IMAGE_AVAILABLE", acquire)
        self.assertIn("PANVK_ANDROID_IMAGE_ACQUIRED", acquire)
        self.assertIn("tracker->destroying", acquire)
        self.assertIn("VK_ERROR_OUT_OF_DATE_KHR", acquire)
        self.assertIn("u_cnd_monotonic_timedwait", acquire)
        self.assertIn("info->timeout == 0", acquire)
        self.assertIn("VK_NOT_READY", acquire)
        waiter = wsi[
            wsi.index("panvk_android_swapchain_wait_for_present2("):
            wsi.index("panvk_android_swapchain_queue_present(")
        ]
        self.assertIn("u_cnd_monotonic_timedwait", waiter)
        self.assertLess(
            waiter.index("present_id <= tracker->completed_present_id"),
            waiter.index("tracker->active_operations++"),
        )
        self.assertNotIn("completed_present_id = MAX2", queue)
        self.assertIn("PANVK_ANDROID_SURFACE_JOB_PRESENT", queue)
        self.assertIn("panvk_android_enqueue_surface_job", queue)
        self.assertIn("mtx_lock(&chain->submit_mutex)", queue)
        self.assertIn("chain->displayed_image_index = image_index", queue)
        self.assertIn("context->embedded = false", queue)
        worker = wsi[
            wsi.index("panvk_android_surface_worker("):
            wsi.index("panvk_android_enqueue_surface_job(")
        ]
        self.assertIn("ASurfaceTransaction_create", worker)
        self.assertIn("ASurfaceTransaction_apply", worker)
        self.assertIn("PANVK_ANDROID_JOB_PROCESSING", worker)
        self.assertIn("job->producer_abandoned", worker)
        self.assertIn("panvk_android_remove_pending_context", worker)
        self.assertIn(
            "if (!transaction_applied && context->released_ahb)",
            wsi,
        )
        self.assertIn("p_atomic_dec_zero(&job->refcount)", wsi[
            wsi.index("panvk_android_enqueue_surface_job("):
            wsi.index("panvk_android_swapchain_wait_for_present2(")
        ])
        self.assertIn("files(lib + '_stub.cpp')",
                      (MESA / "src/android_stub/meson.build").read_text())
        self.assertEqual(
            queue.count(
                "swapchain->get_wsi_image(swapchain, image_index)"
                "->acquired = false;"
            ),
            2,
        )
        self.assertIn("WaitForFences", queue)
        self.assertIn("exceptional DeviceWaitIdle fallback", queue)
        self.assertLess(
            queue.index("if (!swapchain->fences ||"),
            queue.index("DeviceWaitIdle"),
        )
        self.assertEqual(queue.count("DeviceWaitIdle"), 2)
        self.assertIn("if (!swapchain->fences ||", queue)
        self.assertNotIn("PANVK_ANDROID_PRESENT_FENCE=0", queue)
        self.assertIn(
            "wsi_image_signal_info_add_fence(&image_signal_infos[i],\n"
            "                                      swapchain->fences[image_index]);",
            common_wsi,
        )
        self.assertIn("image_signal_infos[i].fence_count,", common_wsi)
        self.assertIn("image_signal_infos[i].fences);", common_wsi)
        self.assertIn("wsi->CreateFence", common_wsi)
        self.assertIn("wsi->ResetFences", common_wsi)
        self.assertIn(
            "wsi_image_signal_info_add_fence(&image_signal_infos[i],",
            common_wsi,
        )
        self.assertIn(
            "wsi_queue_submit2_unordered(wsi, swapchain->blit.queue,",
            common_wsi,
        )
        self.assertLess(queue.index("WaitForFences"),
                        queue.index("panvk_android_enqueue_surface_job"))
        self.assertIn("PANVK_ANDROID_IMAGE_COMPOSITOR", queue)
        waiter_start = waiter.index(
            "while (!tracker->has_completed_present ||"
        )
        self.assertGreater(waiter.index("tracker->error", waiter_start),
                           waiter_start)
        destroy = wsi[
            wsi.index("panvk_android_swapchain_destroy("):
            wsi.index("panvk_wsi_android_create_swapchain(")
        ]
        self.assertIn("tracker->destroying = true", destroy)
        self.assertIn("tracker->pending_contexts", destroy)
        self.assertIn("tracker->release_waiters", destroy)
        self.assertIn("AHardwareBuffer_release", destroy)
        self.assertIn("break;", destroy[destroy.index("pending_contexts"):])
        self.assertIn("drain_failed = true", destroy)
        self.assertIn("PANVK_ANDROID_SURFACE_JOB_DESTROY", destroy)
        self.assertIn("tracker->owned_ahbs", destroy)
        self.assertIn("chain->displayed_image_index = "
                      "context->released_image_index", queue)
        self.assertNotIn("teardown_transaction", wsi)
        self.assertIn("ASurfaceTransaction_reparent", worker)
        self.assertIn("u_cnd_monotonic_timedwait", destroy)
        self.assertNotIn("ASurfaceTransaction_setBuffer(transaction",
                         destroy)
        self.assertIn("drain_failed || tracker->error != VK_SUCCESS", destroy)
        self.assertIn("panvk_android_tracker_tombstone(tracker);",
                      destroy[destroy.index(
                         "drain_failed || tracker->error != VK_SUCCESS"
                      ):])
        self.assertIn("retaining AHardwareBuffers in", destroy)
        tracker_unref = wsi[
            wsi.index("panvk_android_present_tracker_unref("):
            wsi.index("panvk_android_present_tracker_create(")
        ]
        self.assertIn("close(retained->fence_fd);", tracker_unref)
        self.assertIn("tracker->surface_control", tracker_unref)
        self.assertIn("return VK_SUCCESS;", destroy)
        self.assertIn("final tracker tombstone", destroy)
        self.assertIn("pCreateInfo->minImageCount >", wsi)
        self.assertIn("return VK_ERROR_INITIALIZATION_FAILED;", wsi)
        self.assertEqual(wsi.count("ASurfaceTransaction_create();"), 1)
        for operation in (acquire, queue, wsi[
            wsi.index("panvk_android_swapchain_release_images("):
            wsi.index("panvk_android_present_tracker_unref(")
        ]):
            self.assertIn("panvk_android_operation_begin", operation)
            self.assertIn("panvk_android_operation_end", operation)
        self.assertIn("tracker->active_operations++", waiter)
        self.assertIn("panvk_android_operation_end", waiter)
        self.assertIn("active_operations", destroy)
        self.assertIn("panvk_android_tracker_tombstone", destroy)
        self.assertIn("*applied_out = false", wsi)
        self.assertIn("job_applied", queue)
        self.assertIn("os_time_get_absolute_timeout(timeout)", wsi)
        self.assertIn("pCreateInfo->oldSwapchain", wsi)
        self.assertIn("wsi_swapchain_from_handle", wsi)
        worker_attr = wsi[
            wsi.index("panvk_android_present_complete("):
            wsi.index("panvk_android_surface_worker(")
        ]
        self.assertIn("attr_initialized", worker_attr)
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
struct present {
   uint64_t id;
   bool complete;
   struct present *next;
};
struct tracker {
   struct present *head;
   struct present *tail;
   uint64_t completed;
   bool image_available;
};
static struct present *queue_present(struct tracker *tracker, uint64_t id)
{
   struct present *present = calloc(1, sizeof(*present));
   assert(present);
   present->id = id;
   if (tracker->tail)
      tracker->tail->next = present;
   else
      tracker->head = present;
   tracker->tail = present;
   return present;
}
static void complete_present(struct tracker *tracker, struct present *present,
                             bool release_fence_signaled)
{
   present->complete = true;
   if (!release_fence_signaled)
      tracker->image_available = false;
   while (tracker->head && tracker->head->complete) {
      struct present *done = tracker->head;
      tracker->head = done->next;
      if (!tracker->head)
         tracker->tail = NULL;
      if (done->id > tracker->completed)
         tracker->completed = done->id;
      free(done);
   }
}
int main(void)
{
   struct tracker tracker = {0};
   struct present *ten = queue_present(&tracker, 10);
   struct present *eleven = queue_present(&tracker, 11);
   complete_present(&tracker, eleven, false);
   assert(tracker.completed == 0);
   assert(!tracker.image_available);
   complete_present(&tracker, ten, true);
   assert(tracker.completed == 11);
   struct present *without_id = queue_present(&tracker, 0);
   complete_present(&tracker, without_id, true);
   assert(tracker.completed == 11);
   tracker.image_available = true;
   assert(tracker.image_available);
   return 0;
}
""")

    def test_kbase_ring_publishes_before_full_ring_wait(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_gpu_queue.c").read_text()
        start = source.index("static VkResult\nkbase_subqueue_reserve_ring")
        end = source.index("\n/* PANVK_KBASE_HEAP_SLOTS", start)
        helper = source[start:end]
        publish = helper.index("kbase_subqueue_publish(queue, subqueue);")
        wait = helper.index("kbase_subqueue_wait_seqno(")
        assert publish < wait
        assert "if (subq->kbase.insert - extract + required <= KBASE_RINGBUF_SIZE)" in helper

    def test_kbase_ring_waits_for_space_reclaim_after_seqno(self):
        source = (MESA / "src/panfrost/vulkan/csf/panvk_vX_gpu_queue.c").read_text()
        reserve_start = source.index("static VkResult\nkbase_subqueue_reserve_ring")
        reserve = source[
            reserve_start:
            source.index("\n/* PANVK_KBASE_HEAP_SLOTS")
        ]
        wait = source[
            source.index("static VkResult\nkbase_subqueue_wait_seqno(",
                         reserve_start):
            source.index("\nstatic VkResult\nkbase_queue_wait_current")
        ]

        assert "false, required, UINT64_MAX" in reserve
        assert reserve.index("kbase_subqueue_wait_seqno(") > reserve.index(
            "kbase_subqueue_publish(queue, subqueue);"
        )
        assert "ring_space_sufficient" in wait
        assert "seqno_completed" in wait
        assert "ring_space_sufficient" in wait[wait.index("seqno_completed"):]
        assert "kbase_kmod_csf_wait_event" in wait
        assert "KBASE_WAIT_TIMEOUT_NS" in wait

    def test_gpu_prerast_small_gs_layout_is_release_safe(self):
        header = (MESA / "src/panfrost/vulkan/panvk_gpu_prerast.h").read_text()
        draw_c = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()

        assert "PANVK_GPU_PRERAST_SMALL_ARENA_SIZE (2ull * 1024 * 1024)" in header
        assert ("bool fits = gpu_prerast_compact_gs_layout(\n"
                "      cmdbuf, draw, arena_size, layout);") in draw_c
        assert "return fits;" in draw_c
        assert 'if (!gpu_prerast_gs_layout' in draw_c
        assert 'vk_command_buffer_set_error(&cmdbuf->vk,' in draw_c
        assert "VK_ERROR_OUT_OF_DEVICE_MEMORY" in draw_c
        assert "memset(layout, 0, sizeof(*layout));" not in draw_c
        assert "gpu_prerast_vp_prepare(cmdbuf, arena, source, gs_layout," in draw_c
        assert "gs_layout->cap_slots" in draw_c
        assert "draw->indirect.buffer_dev_addr ||\n       gpu_prerast_chunk_wanted" in draw_c
        assert "(!source->vertex.count || !source->instance.count)" in draw_c
        assert 'vk_command_buffer_set_error(&cmdbuf->vk,\n                                     VK_ERROR_OUT_OF_DEVICE_MEMORY);' in draw_c

    def test_gpu_prerast_sizes_each_arena_to_the_draw_requirement(self):
        header = (MESA / "src/panfrost/vulkan/panvk_gpu_prerast.h").read_text()
        device_h = (MESA / "src/panfrost/vulkan/panvk_device.h").read_text()
        device_c = (MESA / "src/panfrost/vulkan/panvk_vX_device.c").read_text()
        draw_c = (MESA / "src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c").read_text()
        mem_c = (MESA / "src/panfrost/vulkan/panvk_priv_bo.c").read_text()

        assert "PANVK_GPU_PRERAST_ARENA_CLASS_COUNT" not in header
        assert "PANVK_GPU_PRERAST_ARENA_TAIL_GUARD 4096" in header
        assert "panvk_gpu_prerast_arena_allocation_size" in header
        assert "PANVK_GPU_PRERAST_LAYOUT_COMPACT" in device_h
        assert "PANVK_GPU_PRERAST_LAYOUT_LEGACY" in device_h
        assert "struct panvk_gpu_prerast_draw_arena" in device_h
        assert "enum panvk_gpu_prerast_layout layout;" in device_h
        assert "gpu_prerast_draw_arenas" in device_h
        assert "bool gpu_prerast_arena_eager;" in device_h
        assert "uint64_t required_size" in device_c
        assert "panvk_gpu_prerast_arena_allocation_size" in device_c
        assert ("if (layout == PANVK_GPU_PRERAST_LAYOUT_COMPACT &&\n"
                "       __builtin_add_overflow(guarded_size,\n"
                "                              PANVK_GPU_PRERAST_ARENA_TAIL_GUARD") in device_c
        assert "panvk_gpu_prerast_arena_allocation_size(guarded_size" in device_c
        assert "alloc_gpu_prerast_arena(dev, allocation_size)" in device_c
        assert "panvk_priv_mem_check_alloc(dev->gpu_prerast_arena)" in device_c
        assert "if (!panvk_priv_mem_check_alloc(arena->mem))\n         continue;" in device_c
        assert ("arena->layout == layout &&\n"
                "          size >= allocation_size && size < best_size") in device_c
        assert "util_dynarray_grow(&dev->gpu_prerast_draw_arenas" in device_c
        assert "if (!slot)" in device_c
        assert "*slot = (struct panvk_gpu_prerast_draw_arena){0};" in device_c
        assert ("dev->gpu_prerast_draw_arenas.size -= sizeof(*slot);\n"
                "      simple_mtx_unlock") in device_c
        allocator = device_c.split(
            "panvk_per_arch(device_gpu_prerast_draw_arena)", 1
        )[1].split("struct panvk_priv_mem\n", 1)[0]
        assert "panvk_pool_free_mem" not in allocator
        assert "gpu_prerast_draw_required_size" in draw_c
        assert "gpu_prerast_draw_arena(cmdbuf, draw, &arena)" in draw_c
        assert "arena_layout == PANVK_GPU_PRERAST_LAYOUT_LEGACY" in draw_c
        assert ("if (*layout == PANVK_GPU_PRERAST_LAYOUT_COMPACT)\n"
                "         *size -= PANVK_GPU_PRERAST_ARENA_TAIL_GUARD;") in draw_c
        assert "arena_size >= PANVK_GPU_PRERAST_ARENA_SIZE" not in draw_c
        assert "gpu_prerast_draw_required_size" in draw_c
        assert "VkResult result = VK_SUCCESS;" in draw_c
        assert ("vk_command_buffer_set_error(&cmdbuf->vk, result)" in draw_c)
        draw_arena = draw_c.split(
            "static bool\ngpu_prerast_draw_arena", 1
        )[1].split("\nstatic void\n", 1)[0]
        assert "if (!panvk_priv_mem_check_alloc(mem))" in draw_arena
        assert "return false;" in draw_arena
        assert "return 0;" not in draw_arena
        assert "*arena = panvk_priv_mem_dev_addr(mem);" in draw_arena
        assert ("dev, PANVK_GPU_PRERAST_ARENA_SIZE,\n"
                "                PANVK_GPU_PRERAST_LAYOUT_LEGACY") in draw_c
        assert ("dev, required_size, layout" in draw_c)
        assert "dev->gpu_prerast_arena_eager ||" in draw_c
        assert "dev->gpu_prerast_arena_eager = gpu_prerast_arena_eager();" in device_c
        draw_arena_init = device_c.split(
            "panvk_per_arch(device_gpu_prerast_arena)", 1
        )[1].split("struct panvk_priv_mem\n", 1)[0]
        assert "if (!tess && panvk_priv_mem_check_alloc(*mem))" in draw_arena_init
        assert "gpu_prerast_arena_layout =" in draw_arena_init
        assert "gpu_prerast_arena_layout =" not in draw_arena_init.split(
            "if (!tess && panvk_priv_mem_check_alloc(*mem))", 1
        )[0]
        assert ("device->gpu_prerast_arena_eager = gpu_prerast_arena_eager();\n"
                "   device->tess_opt.fuse") in device_c
        assert "PANVK_GPU_PRERAST_VS_REGION_END" in draw_c
        assert "draw->indirect.buffer_dev_addr" in draw_c
        assert "gpu_prerast_chunk_wanted(cmdbuf, draw)" in draw_c
        assert "*required_size = PANVK_GPU_PRERAST_ARENA_SIZE" in draw_c
        assert "PANVK_GPU_PRERAST_ARENA_SIZE" in draw_c
        assert "util_dynarray_foreach(&dev->gpu_prerast_draw_arenas" in mem_c
        assert ("#if PAN_ARCH >= 10\n"
                "   simple_mtx_lock(&dev->gpu_prerast_lock);\n"
                "#endif\n"
                "   uint64_t prerast") in mem_c
        assert "prerast += panvk_priv_mem_size(arena->mem);" in mem_c
        assert "simple_mtx_unlock(&dev->gpu_prerast_lock);" in mem_c
        assert draw_c.count("#if PAN_ARCH >= 10") >= 2
        for helper_name in ("gpu_prerast_arena_sync", "gpu_prerast_arena_info"):
            helper = draw_c.split(helper_name, 1)[1].split("\nstruct ", 1)[0]
            assert "#if PAN_ARCH >= 10\n   simple_mtx_lock" in helper
            assert "simple_mtx_unlock" in helper
            assert "#if PAN_ARCH >= 10\n   simple_mtx_unlock" in helper
        for source in (device_c, draw_c, mem_c):
            for access in (
                "util_dynarray_foreach(&dev->gpu_prerast_draw_arenas",
                "util_dynarray_grow(&dev->gpu_prerast_draw_arenas",
            ):
                if access in source:
                    assert "gpu_prerast_lock" in source
        assert "util_dynarray_fini(&device->gpu_prerast_draw_arenas)" in device_c
        for cleanup_marker in (
            "err_free_priv_bos:",
            "panvk_per_arch(destroy_device)",
        ):
            cleanup = device_c.split(cleanup_marker, 1)[1].split(
                "simple_mtx_destroy(&device->gpu_prerast_lock);", 1
            )[0]
            assert "simple_mtx_lock(&device->gpu_prerast_lock)" not in cleanup
            assert "simple_mtx_unlock(&device->gpu_prerast_lock)" not in cleanup
        assert "PANVK_GPU_PRERAST_FIXED" not in draw_c
        assert "PANVK_GPU_PRERAST_RECORD_OFFSET" in draw_c
        assert ("struct panvk_ptr" not in draw_c or
                "panvk_cmd_alloc_dev_mem(cmdbuf, desc, run_bytes, 16)" in draw_c)
        assert "panvk_cmd_alloc_dev_mem(cmdbuf, desc, index_bytes, 16)" in draw_c
        assert "PANVK_GPU_PRERAST_POLY_INDEX_OFFSET +" in header
        assert ("panvk_gpu_prerast_checked_size(\n"
                "          invocations, vs->gpu_prerast.io.record_stride, 16, &bytes)") in draw_c
        assert ("__builtin_add_overflow(PANVK_GPU_PRERAST_RECORD_OFFSET, bytes,\n"
                "                              required_size)") in draw_c
        assert "panvk_gpu_prerast_record_capacity_for(" in draw_c

        helper = header.split(
            "panvk_gpu_prerast_arena_allocation_size", 1
        )[1].split("\n}", 1)[0] + "\n}"
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#define PANVK_GPU_PRERAST_ARENA_ALIGNMENT 4096
#define PANVK_GPU_PRERAST_ARENA_SIZE (64ull * 1024 * 1024)
#define ROUND_DOWN_TO(x, align) ((x) & ~((align) - 1))
static inline bool
""" + "panvk_gpu_prerast_arena_allocation_size" + helper + r"""
int main(void) {
   uint64_t size;
   assert(panvk_gpu_prerast_arena_allocation_size(38 * 1024, &size));
   assert(size == 40 * 1024);
   assert(panvk_gpu_prerast_arena_allocation_size(38 * 1024 + 1, &size));
   assert(size == 40 * 1024);
   assert(panvk_gpu_prerast_arena_allocation_size(100 * 1024, &size));
   assert(size == 100 * 1024);
   assert(panvk_gpu_prerast_arena_allocation_size(1024 * 1024, &size));
   assert(size == 1024 * 1024);
   assert(panvk_gpu_prerast_arena_allocation_size(3 * 1024 * 1024, &size));
   assert(size == 3 * 1024 * 1024);
   assert(panvk_gpu_prerast_arena_allocation_size(PANVK_GPU_PRERAST_ARENA_SIZE,
                                                   &size));
   assert(size == PANVK_GPU_PRERAST_ARENA_SIZE);
   assert(!panvk_gpu_prerast_arena_allocation_size(
      PANVK_GPU_PRERAST_ARENA_SIZE + 1, &size));
   assert(!panvk_gpu_prerast_arena_allocation_size(UINT64_MAX, &size));
   assert(!panvk_gpu_prerast_arena_allocation_size(1, NULL));
   assert(!panvk_gpu_prerast_arena_allocation_size(0, &size));
   return 0;
}
""")

    def test_nested_maps_are_reference_counted(self):
        source = (MESA / "src/panfrost/vulkan/panvk_device_memory.c").read_text()
        header = (MESA / "src/panfrost/vulkan/panvk_device_memory.h").read_text()
        assert "uint32_t map_count;" in header
        assert "mem->addr.map_count++;" in source
        assert "if (mem->addr.map_count > 1)" in source
        assert "Nested map mode does not match first map." in source
        assert "Nested map reference count overflow." in source
        assert "mem->addr.unmap_reserve |=" in source
        assert "if (mem->addr.map_count > 1)" in source
        assert "mem->addr.map_count = 0;" in source
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
struct mapped_memory {
   void *host;
   uint32_t map_count;
   bool placed;
   bool reserve;
};
static void *map_memory(struct mapped_memory *m, void *base, size_t offset,
                        bool placed)
{
   if (m->host) {
      assert(m->placed == placed);
      assert(m->map_count != UINT32_MAX);
      m->map_count++;
      return (char *)m->host + offset;
   }
   m->host = base;
   m->map_count = 1;
   m->placed = placed;
   m->reserve = false;
   return (char *)m->host + offset;
}
static bool unmap_memory(struct mapped_memory *m, bool reserve, bool fail)
{
   assert(m->host && m->map_count);
   m->reserve |= reserve;
   if (m->map_count > 1) {
      m->map_count--;
      return false;
   }
   if (fail)
      return false;
   m->map_count = 0;
   m->host = NULL;
   m->placed = false;
   const bool do_reserve = m->reserve;
   m->reserve = false;
   (void)do_reserve;
   return true;
}
int main(void)
{
   struct mapped_memory m = {0};
   char storage[32];
   assert(map_memory(&m, storage, 0, false) == storage);
   assert(map_memory(&m, NULL, 8, false) == storage + 8);
   assert(m.map_count == 2);
   assert(!unmap_memory(&m, false, false));
   assert(m.host == storage && m.map_count == 1);
   assert(!unmap_memory(&m, true, true));
   assert(m.host == storage && m.map_count == 1 && m.reserve);
   assert(unmap_memory(&m, false, false));
   assert(!m.host && m.map_count == 0);

   assert(map_memory(&m, storage, 0, true) == storage);
   assert(map_memory(&m, NULL, 4, true) == storage + 4);
   assert(m.placed && m.map_count == 2);
   assert(!unmap_memory(&m, true, false));
   assert(!unmap_memory(&m, false, true));
   assert(m.host == storage && m.map_count == 1 && m.reserve);
   assert(unmap_memory(&m, false, false));
   assert(!m.host && !m.placed && !m.reserve);
   return 0;
}
""")

    def test_zero_color_mask_preserves_blend_destination(self):
        source = (MESA / "src/panfrost/lib/pan_blend.c").read_text()
        start = source.index("bool\npan_blend_reads_dest")
        end = source.index("\n/* Create the descriptor", start)
        panvk = (MESA / "src/panfrost/vulkan/panvk_vX_blend.c").read_text()
        assert "if (!cb->attachments[i].write_mask)" not in panvk
        headers = r"""
#include <assert.h>
#include <stdbool.h>
enum pipe_blendfactor {
   PIPE_BLENDFACTOR_ZERO,
   PIPE_BLENDFACTOR_ONE,
   PIPE_BLENDFACTOR_SRC_COLOR,
   PIPE_BLENDFACTOR_DST_COLOR,
   PIPE_BLENDFACTOR_SRC_ALPHA,
   PIPE_BLENDFACTOR_DST_ALPHA,
   PIPE_BLENDFACTOR_SRC_ALPHA_SATURATE,
};
struct pan_blend_equation {
   unsigned color_mask;
   bool blend_enable;
   unsigned rgb_func, alpha_func;
   enum pipe_blendfactor rgb_src_factor, rgb_dst_factor;
   enum pipe_blendfactor alpha_src_factor, alpha_dst_factor;
};
static bool is_min_max(unsigned function) { return false; }
static bool is_dest_factor(enum pipe_blendfactor factor, bool alpha)
{
   if (factor == PIPE_BLENDFACTOR_DST_ALPHA ||
       factor == PIPE_BLENDFACTOR_DST_COLOR)
      return true;
   return !alpha && factor == PIPE_BLENDFACTOR_SRC_ALPHA_SATURATE;
}
"""
        helper = source[start:end]
        run_c(headers + helper + r"""
int main(void)
{
   struct pan_blend_equation eq = {
      .color_mask = 0,
      .blend_enable = false,
   };
   assert(pan_blend_reads_dest(eq));
   eq.color_mask = 0x5;
   assert(pan_blend_reads_dest(eq));
   eq.color_mask = 0xf;
   eq.blend_enable = true;
   eq.rgb_src_factor = PIPE_BLENDFACTOR_ZERO;
   eq.rgb_dst_factor = PIPE_BLENDFACTOR_ZERO;
   eq.alpha_src_factor = PIPE_BLENDFACTOR_ZERO;
   eq.alpha_dst_factor = PIPE_BLENDFACTOR_ZERO;
   assert(!pan_blend_reads_dest(eq));
   return 0;
}
""")

    def test_push_set_storage_covers_combined_descriptor_stride(self):
        layout = (MESA / "src/panfrost/vulkan/panvk_descriptor_set_layout.h").read_text()
        desc_state = (MESA / "src/panfrost/vulkan/panvk_cmd_desc_state.h").read_text()
        meta = (MESA / "src/panfrost/vulkan/panvk_cmd_meta.h").read_text()
        assert "MAX_PUSH_SET_DESCS            (MAX_PUSH_DESCS * 6)" in layout
        assert "descs[MAX_PUSH_SET_DESCS]" in desc_state
        assert meta.count("desc_storage[MAX_PUSH_SET_DESCS]") == 2
        run_c(r"""
#include <assert.h>
#include <stdint.h>
#include <string.h>
#define MAX_PUSH_DESCS 32
#define MAX_PUSH_SET_DESCS (MAX_PUSH_DESCS * 6)
#define PANVK_DESCRIPTOR_SIZE 32
struct opaque_desc { uint32_t data[8]; };
struct push_set { struct opaque_desc descs[MAX_PUSH_SET_DESCS]; };
struct save_ctx { struct opaque_desc descs[MAX_PUSH_SET_DESCS]; };
int main(void) {
   struct guard {
      uint32_t before;
      struct push_set set;
      uint32_t after;
   } g = { .before = 0x12345678, .after = 0x87654321 };
   struct save_ctx save;
   memset(g.set.descs, 0xa5, sizeof(g.set.descs));
   for (unsigned i = 0; i < 32; i++)
      memset(&g.set.descs[i * 6], 0x5a, 6 * PANVK_DESCRIPTOR_SIZE);
   memcpy(save.descs, g.set.descs, sizeof(save.descs));
   memset(g.set.descs, 0, sizeof(g.set.descs));
   assert(g.before == 0x12345678 && g.after == 0x87654321);
   assert(memcmp(save.descs, g.set.descs, sizeof(save.descs)) != 0);
   memcpy(g.set.descs, save.descs, sizeof(g.set.descs));
   assert(memcmp(save.descs, g.set.descs, sizeof(save.descs)) == 0);
   assert(g.before == 0x12345678 && g.after == 0x87654321);
   return 0;
}
""")

    def test_bc_lowmem_requires_explicit_opt_in(self):
        source = (MESA / "src/panfrost/vulkan/panvk_physical_device.c").read_text()
        start = source.index("static int panvk_bc_mode_lowmem = -1;")
        end = source.index("\n/* PANVK_BC_LM_OPTS", start)
        run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#ifndef ARRAY_SIZE
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#endif
#define BITFIELD_BIT(i) (1u << (i))
enum pipe_format {
   PIPE_FORMAT_ETC2_RGB8, PIPE_FORMAT_ETC2_SRGB8,
   PIPE_FORMAT_ETC2_RGB8A1, PIPE_FORMAT_ETC2_SRGB8A1,
   PIPE_FORMAT_ETC2_RGBA8, PIPE_FORMAT_ETC2_SRGBA8,
   PIPE_FORMAT_ETC2_R11_UNORM, PIPE_FORMAT_ETC2_R11_SNORM,
   PIPE_FORMAT_ETC2_RG11_UNORM, PIPE_FORMAT_ETC2_RG11_SNORM,
};
struct pan_format { bool hw; unsigned texfeat_bit; };
struct test_props { unsigned gpu_id; uint32_t compressed; };
struct panvk_physical_device {
   struct { struct { struct test_props props; } *dev; } kmod;
   struct { struct pan_format all[10]; } formats;
};
static const char *mode;
static unsigned warnings;
static bool emulation = true, debug_compute, debug_no_gs;
static const char *os_get_option(const char *name)
{
   assert(!strcmp(name, "PANVK_BC_MODE"));
   return mode;
}
#define mesa_logw(...) (++warnings)
#define PANVK_DEBUG(name) debug_##name
#define debug_BC_COMPUTE debug_compute
#define debug_NO_GS debug_no_gs
static unsigned pan_arch(unsigned gpu_id) { return gpu_id; }
static bool panvk_bc_emul_enabled(const struct panvk_physical_device *device)
{
   return emulation;
}
static uint32_t pan_query_compressed_formats(const struct test_props *props)
{
   return props->compressed;
}
""" + source[start:end] + r"""
int main(void)
{
   struct panvk_physical_device device = {0};
   typeof(*device.kmod.dev) kmod = {
      .props = { .gpu_id = 11, .compressed = 0x3ff },
   };
   device.kmod.dev = &kmod;
   for (unsigned i = 0; i < 10; i++)
      device.formats.all[i] = (struct pan_format){true, i};

   const char *modes[] = {NULL, "exact", "lowmem", "invalid", ""};
   for (unsigned i = 0; i < ARRAY_SIZE(modes); i++) {
      mode = modes[i];
      warnings = 0;
      panvk_bc_mode_lowmem = -1;
      assert(panvk_bc_lowmem_enabled(&device) == (i == 2));
      assert(warnings == (i >= 3));
   }

   mode = "lowmem";
   panvk_bc_mode_lowmem = -1;
   assert(panvk_bc_lowmem_enabled(&device));
   kmod.props.gpu_id = 9;
   assert(!panvk_bc_lowmem_enabled(&device));
   kmod.props.gpu_id = 11;
   emulation = false;
   assert(!panvk_bc_lowmem_enabled(&device));
   emulation = true;
   debug_compute = true;
   assert(!panvk_bc_lowmem_enabled(&device));
   debug_compute = false;
   debug_no_gs = true;
   assert(!panvk_bc_lowmem_enabled(&device));
   debug_no_gs = false;
   for (unsigned i = 0; i < 10; i++) {
      device.formats.all[i].hw = false;
      assert(!panvk_bc_lowmem_enabled(&device));
      device.formats.all[i].hw = true;
      kmod.props.compressed = 0x3ff & ~BITFIELD_BIT(i);
      assert(!panvk_bc_lowmem_enabled(&device));
      kmod.props.compressed = 0x3ff;
   }
   kmod.props.compressed = 0x3ff;
   assert(panvk_bc_lowmem_enabled(&device));
   return 0;
}
""")

    def test_bc_shadow_afrc_requires_explicit_opt_in(self):
        source = (MESA / "src/panfrost/vulkan/panvk_image.c").read_text()
        start = source.index("static void\npanvk_bc_shadow_info(")
        parser_start = source.find("static unsigned\npanvk_bc_afrc_cu(")
        if parser_start >= 0:
            start = parser_start
        cache_start = source.find("static unsigned panvk_bc_afrc_value;")
        if cache_start >= 0:
            start = cache_start
        end = source.index("\nstatic VkResult", start)
        debug_source = (MESA / "src/util/u_debug.c").read_text()
        debug_start = debug_source.index("int64_t\ndebug_parse_num_option(")
        debug_end = debug_source.index("\nint64_t\ndebug_get_num_option(", debug_start)
        format_source = (MESA / "src/panfrost/lib/pan_format.h").read_text()
        modifiers_start = format_source.index("#define PAN_SUPPORTED_MODIFIERS(")
        modifiers_end = format_source.index("\nstatic inline bool", modifiers_start)
        image_header = (MESA / "src/panfrost/vulkan/panvk_image.h").read_text()
        compact_format = re.search(
            r"static inline VkFormat\s+panvk_bc_compact_format\(.*?\n\}",
            image_header, re.DOTALL,
        ).group()
        selection_start = source.index("static uint64_t\npanvk_image_get_mod_from_list(")
        selection_end = source.index("\nstatic uint64_t\npanvk_image_get_mod(", selection_start)
        headers = (
            f'#include "{MESA}/include/vulkan/vulkan_core.h"\n'
            f'#include "{MESA}/include/drm-uapi/drm_fourcc.h"\n'
            f'#include "{MESA}/src/util/u_call_once.h"\n'
        )
        run_c(headers + r"""
#include <assert.h>
#include <stdbool.h>
#include <ctype.h>
#include <errno.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <threads.h>
#include <unistd.h>
#ifndef ARRAY_SIZE
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#endif
""" + format_source[modifiers_start:modifiers_end] +
              debug_source[debug_start:debug_end] + compact_format + r"""
struct test_props { bool afrc; };
struct panvk_physical_device {
   struct { struct { struct test_props props; } *dev; } kmod;
};
struct panvk_image {
   struct {
      struct { struct { void *physical; } *device; } base;
      VkFormat format;
      VkImageCreateFlags create_flags;
      VkExtent3D extent;
      uint32_t mip_levels, array_layers;
   } vk;
   VkFormat bc_format;
   bool xcoded;
};
struct pan_image_usage { unsigned fallback; };
static const char *afrc_option;
static atomic_uint warnings, option_reads, ready;
static atomic_bool go;
static unsigned expected_cu;
static struct panvk_image template;
const char *os_get_option(const char *name)
{
   assert(!strcmp(name, "PANVK_BC_AFRC"));
   atomic_fetch_add(&option_reads, 1);
   return afrc_option;
}
int64_t debug_get_num_option(const char *name, int64_t fallback)
{
   return debug_parse_num_option(os_get_option(name), fallback);
}
#define mesa_logw(...) atomic_fetch_add(&warnings, 1)
static struct panvk_physical_device *to_panvk_physical_device(void *physical)
{
   return physical;
}
static bool pan_query_afrc(const struct test_props *props) { return props->afrc; }
static bool panvk_bc_xcoded(const struct panvk_image *image) { return image->xcoded; }
static bool drm_find_modifier(uint64_t mod, const uint64_t *mods, uint32_t count)
{
   for (uint32_t i = 0; i < count; i++)
      if (mods[i] == mod) return true;
   return false;
}
static bool panvk_image_can_use_mod(struct panvk_image *image,
                                   const struct pan_image_usage *usage,
                                   uint64_t mod, bool optimal_only)
{
   if (drm_is_afrc(mod) || mod == DRM_FORMAT_MOD_LINEAR) return true;
   if (drm_is_afbc(mod)) return usage->fallback == 0;
   return usage->fallback < 2;
}
""" + source[selection_start:selection_end] + source[start:end] + r"""
static int check_shadows(void *data)
{
   struct panvk_image image = template;
   atomic_fetch_add(&ready, 1);
   while (!atomic_load(&go)) thrd_yield();
   VkImageCreateInfo info;
   VkImageDrmFormatModifierListCreateInfoEXT afrc = {0};
   const VkFormat formats[] = {
      VK_FORMAT_BC1_RGB_UNORM_BLOCK, VK_FORMAT_BC1_RGB_SRGB_BLOCK,
      VK_FORMAT_BC1_RGBA_UNORM_BLOCK, VK_FORMAT_BC1_RGBA_SRGB_BLOCK,
      VK_FORMAT_BC2_UNORM_BLOCK, VK_FORMAT_BC2_SRGB_BLOCK,
      VK_FORMAT_BC3_UNORM_BLOCK, VK_FORMAT_BC3_SRGB_BLOCK,
      VK_FORMAT_BC7_UNORM_BLOCK, VK_FORMAT_BC7_SRGB_BLOCK,
   };
   for (unsigned i = 0; i < sizeof(formats) / sizeof(formats[0]); i++) {
      image.vk.format = formats[i];
      panvk_bc_shadow_info(&image, &info, &afrc);
      if (!expected_cu) {
         assert(info.tiling == VK_IMAGE_TILING_OPTIMAL);
         assert(info.pNext == NULL);
         for (unsigned fallback = 0; fallback < 3; fallback++) {
            struct pan_image_usage usage = { .fallback = fallback };
            uint64_t mod = panvk_image_get_mod_from_list(&image, &usage, NULL, 0);
            assert(!drm_is_afrc(mod));
            if (fallback == 0) assert(drm_is_afbc(mod));
            if (fallback == 1) assert(mod == DRM_FORMAT_MOD_ARM_16X16_BLOCK_U_INTERLEAVED);
            if (fallback == 2) assert(mod == DRM_FORMAT_MOD_LINEAR);
         }
      } else {
         assert(info.tiling == VK_IMAGE_TILING_DRM_FORMAT_MODIFIER_EXT);
         assert(info.pNext == &afrc && afrc.drmFormatModifierCount == 1);
         assert(*afrc.pDrmFormatModifiers ==
                DRM_FORMAT_MOD_ARM_AFRC(AFRC_FORMAT_MOD_CU_SIZE_P0(expected_cu / 8 - 1)));
         struct pan_image_usage usage = {0};
         assert(panvk_image_get_mod_from_list(
                   &image, &usage, afrc.pDrmFormatModifiers, 1) ==
                *afrc.pDrmFormatModifiers);
      }
      image.vk.create_flags = VK_IMAGE_CREATE_CUBE_COMPATIBLE_BIT;
      panvk_bc_shadow_info(&image, &info, &afrc);
      assert(info.tiling == VK_IMAGE_TILING_OPTIMAL && info.pNext == NULL);
      image.vk.create_flags = 0;
   }
   const VkFormat rgtc[] = {
      VK_FORMAT_BC4_UNORM_BLOCK, VK_FORMAT_BC4_SNORM_BLOCK,
      VK_FORMAT_BC5_UNORM_BLOCK, VK_FORMAT_BC5_SNORM_BLOCK,
   };
   for (unsigned i = 0; i < ARRAY_SIZE(rgtc); i++) {
      image.vk.format = rgtc[i];
      for (unsigned wide = 0; wide < 2; wide++) {
         image.bc_format = panvk_bc_compact_format(image.vk.format, wide);
         assert(image.bc_format != VK_FORMAT_R8G8B8A8_UNORM);
         panvk_bc_shadow_info(&image, &info, &afrc);
         assert(info.tiling == VK_IMAGE_TILING_OPTIMAL && info.pNext == NULL);
      }
   }
   image.xcoded = true;
   panvk_bc_shadow_info(&image, &info, &afrc);
   assert(info.usage == VK_IMAGE_USAGE_SAMPLED_BIT);
   assert(info.tiling == VK_IMAGE_TILING_DRM_FORMAT_MODIFIER_EXT);
   assert(*afrc.pDrmFormatModifiers == DRM_FORMAT_MOD_ARM_16X16_BLOCK_U_INTERLEAVED);
   return 0;
}
int main(void)
{
   struct panvk_physical_device physical = {0};
   typeof(*physical.kmod.dev) kmod = { .props.afrc = true };
   physical.kmod.dev = &kmod;
   typeof(*template.vk.base.device) device = { .physical = &physical };
   template = (struct panvk_image){
      .bc_format = VK_FORMAT_R8G8B8A8_UNORM,
      .vk = { .base.device = &device, .format = VK_FORMAT_BC3_UNORM_BLOCK,
              .extent = {4, 4, 1}, .mip_levels = 1, .array_layers = 1 },
   };
   const struct { const char *option; unsigned cu, warnings; } cases[] = {
      {NULL, 0, 0}, {"0", 0, 0}, {"16", 16, 0}, {"24", 24, 0},
      {"32", 32, 0}, {"0x10", 16, 0}, {"020", 16, 0},
      {" 16", 0, 1}, {"\t16", 0, 1}, {"16 ", 0, 1}, {"16\n", 0, 1},
      {"16abc", 0, 1}, {"16junk", 0, 1}, {"4294967312", 0, 1},
      {"-4294967280", 0, 1}, {"", 0, 1}, {"invalid", 0, 1},
      {"-1", 0, 1}, {"-16", 0, 1}, {"8", 0, 1}, {"33", 0, 1},
      {"9223372036854775808", 0, 1}, {"999999999999999999999999999999", 0, 1},
   };
   for (unsigned i = 0; i < ARRAY_SIZE(cases); i++) {
      afrc_option = cases[i].option;
      expected_cu = cases[i].cu;
      /* Each child starts before the first query, with a fresh once_flag. */
      pid_t pid = fork();
      assert(pid >= 0);
      if (!pid) {
         alarm(10);
         thrd_t threads[16];
         for (unsigned t = 0; t < ARRAY_SIZE(threads); t++)
            assert(thrd_create(&threads[t], check_shadows, NULL) == thrd_success);
         while (atomic_load(&ready) != ARRAY_SIZE(threads)) thrd_yield();
         atomic_store(&go, true);
         for (unsigned t = 0; t < ARRAY_SIZE(threads); t++) {
            int result;
            assert(thrd_join(threads[t], &result) == thrd_success && result == 0);
         }
         assert(atomic_load(&option_reads) == 1);
         assert(atomic_load(&warnings) == cases[i].warnings);
         afrc_option = expected_cu ? "0" : "16";
         VkImageCreateInfo info;
         VkImageDrmFormatModifierListCreateInfoEXT afrc = {0};
         panvk_bc_shadow_info(&template, &info, &afrc);
         assert((info.tiling == VK_IMAGE_TILING_DRM_FORMAT_MODIFIER_EXT) ==
                (expected_cu != 0));
         assert(atomic_load(&option_reads) == 1);
         kmod.props.afrc = false;
         panvk_bc_shadow_info(&template, &info, &afrc);
         assert(info.tiling == VK_IMAGE_TILING_OPTIMAL && info.pNext == NULL);
         _exit(0);
      }
      int status;
      assert(waitpid(pid, &status, 0) == pid);
      assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
   }
   return 0;
}
""")

    def test_sw_wsi_options_compile_with_and_without_android(self):
        source = (MESA / "src/panfrost/vulkan/panvk_wsi.c").read_text()
        source = re.sub(r"^#include .*\n", "", source, flags=re.MULTILINE)
        definitions = re.compile(
            r"DEBUG_GET_ONCE_BOOL_OPTION\(panvk_wsi_sw_(?:cached|defer_reply),.*?\);"
            r"|static bool\s+panvk_wsi_sw_(?:cached|defer_reply)_enabled"
            r"\(void\)\s*\{[^}]*\}",
            re.DOTALL,
        )
        for android in (False, True):
            with self.subTest(android=android):
                command = [os.environ.get("CC", "cc"), "-E", "-P", "-x", "c", "-"]
                if android:
                    command.append("-DVK_USE_PLATFORM_ANDROID_KHR")
                result = subprocess.run(
                    command, input=source, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                helpers = "\n".join(definitions.findall(result.stdout))
                run_c(r"""
#include <stdbool.h>
#define DEBUG_GET_ONCE_BOOL_OPTION(name, env, value) \
   static bool debug_get_option_##name(void) { return value; }
""" + helpers + r"""
int main(void)
{
   (void)panvk_wsi_sw_cached_enabled();
   (void)panvk_wsi_sw_defer_reply_enabled();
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
