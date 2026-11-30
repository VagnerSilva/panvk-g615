# Queue-Local GPU Prerast Arenas Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `executing-plans` to implement this plan task-by-task. Keep every Mesa source change in a reviewable project patch; do not apply it to `work/mesa`.

**Goal:** Prevent concurrent Vulkan queues from using the same GPU prerast/tessellation scratch arenas while preserving command-buffer reuse and independent queue progress.

**Architecture:** Allocate arena storage lazily per `VkQueue`, not per recorded command buffer. Recorded CS streams resolve arena bases, queue-private scratch, and ownership sync words through the active queue's subqueue context (`PANVK_CS_REG_SUBQUEUE_CTX`) at execution time. The precompiled-kernel dispatcher copies immutable push/data templates into queue-private FAU scratch and applies explicit arena/scratch relocations before each dispatch; direct compute and generated draw paths use the same per-subqueue scratch bases. Copy mutable parameter structs into queue-private arena-kind scratch and patch only those copies; never write queue-dependent values into shared recorded command-buffer memory. Preserve the existing compute-to-vertex/tiler handoff and event-memory wakeup behavior; do not serialize whole submissions.

**Tech Stack:** Mesa PanVK C, CSF command builder, project patch series, Python `unittest`, Vulkan C regression harness.

**Spec:** [two_queue_arena.c](../../../tests/dxvk/vulkan/two-queue-arena/two_queue_arena.c) and [tests/dxvk/README.md](../../../tests/dxvk/README.md); the user approved the queue-local arena direction in this conversation.

## Global Constraints

- Target only Moto G86 / Mali-G615 MC2 / PAN_ARCH 11 / Kbase CSF for device evidence.
- Never edit or reset `work/mesa`; deliver Mesa changes as a patch under `patches/csf-v11/`.
- Preserve command buffers' ability to be submitted on either compatible queue, including `SIMULTANEOUS_USE` secondary command buffers.
- Keep arena allocations lazy; do not allocate arena memory for queues that submit no command buffer requiring it.
- Do not add host waits or whole-submission serialization to protect arena use.
- Keep the second tessellation arena optional and account for queue-local memory in the existing memory report.
- Never GPU-patch `push.gpu`, `td.gpu`, `cd.gpu`, or other command-buffer-owned data with queue-specific addresses; simultaneous queue execution must use distinct queue-private copies.
- Emit the runtime queue-private FAU/push pointer into compute and vertex/tiler state from the active subqueue context; an immediate recorded pointer is not queue-safe.
- Run no GPU functional test until the candidate correction is built and its ICD identity is verified.
- Do not commit this plan or create any commit without separate explicit authorization.

## Review Focus

- The same simultaneous-use secondary submitted on both queues must resolve distinct arena bases; cover with `sec` mode and per-queue host assertions.
- A recorded command buffer submitted on a different queue must use that submitting queue's context, not an address captured at record time; cover with a host regression and `two` mode.
- Tessellation and nested prerast draws must select the correct per-queue first/second arena and ready/free sync pair; cover both optional arena configurations in host tests.
- Arena allocation failure must return `VK_ERROR_OUT_OF_DEVICE_MEMORY` before publishing any queue submission; cover with allocation-failure injection.
- A queue waiting on a host event must not prevent the other queue from completing its arena draw; retain the bounded `host` mode regression.

## Record-Time Arena Capture Audit (`patches/csf-v11/`)

Eliminate every record-time `panvk_priv_mem_dev_addr(dev->gpu_prerast_*arena*)` and `dev->gpu_prerast_syncs` capture across the series (`018`, `065`, `082`, `089`, `094`, `205`, `214`, `215`, `223`):

1. **Ownership sync words (`082`, `215` — `gpu_prerast_arena_sync`):** Replace `uint64_t arena` lookup against `dev->gpu_prerast_*arena*` and `cs_move64_to(..., dev->gpu_prerast_syncs + off)` with `enum panvk_gpu_prerast_arena_id` resolved relative to `cs_subqueue_ctx_reg(b)` inside each queue's `syncobjs` event-memory BO (one non-overlapping 16-byte-aligned ownership-sync slot per arena ID; each slot carries one `panvk_cs_sync32`).
2. **Base prerast draw (`018`, `205` — `gpu_prerast_draw`):** Stop calling `device_gpu_prerast_arena(dev, false)` at record time. Record `BIT(DRAW)` in `cmdbuf->state.gpu_prerast_arena_mask`; place mutable `params` in the queue's DRAW scratch slot and copy push-uniform templates into that queue/subqueue's private FAU scratch. Emit `cs_load64` + `cs_add64` + `cs_store64` to patch only queue-private memory before `gpu_prerast_launch_cs`.
3. **GS viewport ordered runs (`089`):** Replace direct `dev->gpu_prerast_arena` reads in the viewport-run emission loop with `panvk_cs_load_prerast_arena(b, DRAW)` so per-run offsets are computed on the GPU from the active subqueue context.
4. **GPU large/indirect draw chunk loop (`094`):** Replace `const uint64_t arena = panvk_priv_mem_dev_addr(dev->gpu_prerast_arena)` with `panvk_cs_load_prerast_arena(b, DRAW)` initializing the chunk-loop base register. Copy mutable `panlib_chunk_draw`, fan state/index data, and FAU templates into queue-private DRAW scratch before use; patch only those copies.
5. **Tessellation & alternating tess arenas (`065`, `205`, `214`, `215` — `gpu_prerast_tess`):** Stop calling `device_gpu_prerast_tess_arena` / `tess_arena2` and reading `dev->gpu_prerast_arena` (nested) at record time. Select `TESS` vs `TESS2` per command buffer (recording `BIT(TESS)` / `BIT(TESS2)` and `BIT(DRAW)` when nested), load bases at execution via `panvk_cs_load_prerast_arena`, and copy mutable `panlib_tess_draw` plus TCS/TES FAU templates into queue-private scratch. Patch and dispatch using those copies, including the first-step setup (`214`).
6. **Device-to-queue lifecycle (`018`, `065`, `097`, `205`, `215`):** Move `gpu_prerast_arenas[COUNT]` and bounded mutable scratch slots from `panvk_device` to `panvk_gpu_queue`, remove `dev->gpu_prerast_syncs`, `dev->gpu_prerast_lock`, and `device_gpu_prerast_arena*()`, and allocate lazily per queue in `panvk_queue_prepare_prerast_arenas()` before submit publication.
7. **Command buffer mask propagation (`panvk_cmd_buffer.h`, `panvk_vX_cmd_buffer.c`):** Track `uint8_t gpu_prerast_arena_mask` in `cmdbuf->state`, reset on `BeginCommandBuffer`, and OR-propagate `secondary->state.gpu_prerast_arena_mask` in `CmdExecuteCommands`.
8. **Per-queue memory accounting (`223`):** Replace device-level `dev->gpu_prerast_*arena*` size summation with queue-local arena accounting on lazy allocation and queue teardown.

---

### Task 1: Implement queue-local lazy arenas and dynamic CS address patching

**Files:**

- Modify the F2 candidate source in a disposable session worktree (never `work/mesa`), then generate a patch at `patches/csf-v11/drafts/246-queue-local-prerast-arenas.patch`.
- Source paths represented by the patch: `src/panfrost/vulkan/panvk_device.h`, `panvk_vX_device.c`, `panvk_priv_bo.c`, `panvk_gpu_prerast.h`, `panvk_cmd_precomp.h`, `csf/panvk_queue.h`, `csf/panvk_cmd_buffer.h`, `csf/panvk_vX_gpu_queue.c`, `csf/panvk_vX_cmd_buffer.c`, `csf/panvk_vX_cmd_draw.c`, `csf/panvk_vX_cmd_dispatch.c`, and `csf/panvk_vX_cmd_precomp.c`.
- Test: `tests/test_g615_shared_fixes.py`.

**Interfaces:**

- Add `enum panvk_gpu_prerast_arena_id` with `DRAW`, `TESS`, `TESS2`, and `COUNT`.
- Store `struct panvk_priv_mem gpu_prerast_arenas[PANVK_GPU_PRERAST_ARENA_COUNT]` on each `panvk_gpu_queue`.
- Store `uint64_t gpu_prerast_arenas[PANVK_GPU_PRERAST_ARENA_COUNT]` in each `panvk_cs_subqueue_context`; initialize/update all subqueue contexts for that queue before its first arena-using submit.
- Store queue-private prerast scratch bases in each relevant subqueue context. Scratch must have distinct DRAW/TESS/TESS2 mutable-data slots and distinct compute versus vertex/tiler FAU areas; the TESS/TESS2 slots remain separate while their existing ready/free protocol permits overlap.
- Track required arena kinds in `panvk_cmd_buffer.state.gpu_prerast_arena_mask`; propagate the mask from secondary to primary in `CmdExecuteCommands`.
- Implement `panvk_queue_prepare_prerast_arenas(struct panvk_gpu_queue *, const struct vk_queue_submit *) -> VkResult`, called before command-buffer streams are published. It lazily allocates only the arena kinds required by the submitted command buffers and fails the submit on allocation failure.
- Provide `panvk_cs_load_prerast_arena(struct cs_builder *, struct cs_index dst, enum panvk_gpu_prerast_arena_id, uint64_t offset) -> void` loading from `cs_subqueue_ctx_reg()` into the caller-provided scratch register and adding `offset` with `cs_add_imm64`. Use `cs_store64` to patch runtime arena pointers into GPU parameter structs and push-uniform buffers (`gpu_prerast_draw`, GS viewport runs, chunk loop, and tessellation/nested draws). Resolve ownership sync addresses from the active queue's `syncobjs` event-memory BO via `cs_subqueue_ctx_reg()`, not device-global `gpu_prerast_syncs`.
- Add a queue-private scratch-address helper and dynamic dispatch/draw FAU binding. Copy recorded templates into the active queue's arena/subqueue scratch slot, patch the copies, and point CS dispatch/draw state at those copies; recorded `push.gpu`, `td.gpu`, `cd.gpu`, and fan buffers remain read-only during execution.
- Extend `panvk_precomp_ctx` with a bounded relocation list for explicit fields in precompiled-kernel arguments. In queue-private mode, `dispatch_precomp` copies the recorded push/data template to the current arena's COMPUTE_FAU scratch, applies only the registered arena/scratch address relocations, then binds that scratch through the dynamic FAU register. Ordinary precompiled dispatches retain the existing record-time path.

- [ ] **Step 1: Add failing host regressions** `test_prerast_arena_context_is_queue_local`, `test_prerast_secondary_arena_requirements_reach_submit`, `test_prerast_arena_alloc_failure_prevents_submit`, and `test_prerast_cs_patches_runtime_arena_pointers_without_record_capture`. Assert distinct bases/sync/scratch addresses for two queues, queue-independent immutable recorded data (no GPU stores to command-buffer allocations), propagated secondary requirements, lazy allocation, and no submit after allocation failure.
- [ ] **Step 2: Run the focused tests and verify they fail** with the current device-global arena implementation.
- [ ] **Step 3: Implement per-queue lazy allocation and context publication.** Move arena BOs and bounded scratch slots to `panvk_gpu_queue`, keep allocation cleanup symmetric on queue-create failure and queue destruction, expand the queue sync-object layout with non-overlapping 16-byte-aligned arena ownership-sync slots (one `panvk_cs_sync32` initialized to one per arena), and implement `panvk_queue_prepare_prerast_arenas()`.
- [ ] **Step 4: Convert all record-time arena paths** (base draw, GS params/viewport runs, chunk/fan loops, tessellation/nested draws, ownership syncs) to resolve bases from `cs_subqueue_ctx_reg()`. Copy and patch only queue-private parameter/descriptor/FAU scratch; add explicit precompiled-kernel relocations in `panvk_cmd_precomp.h` and `panvk_vX_cmd_precomp.c`, plus runtime FAU-pointer emission in `panvk_vX_cmd_dispatch.c` and the generated-draw state path in `panvk_vX_cmd_draw.c`. Never patch shared command-buffer allocations.
- [ ] **Step 5: Update memory accounting** to include all queue-local arenas and scratch slots on lazy allocation and subtract them when the queue is destroyed.
- [ ] **Step 6: Run the focused host tests and verify they pass.** Also run the existing relevant `test_g615_shared_fixes.py` suite.
- [ ] **Step 7: Generate and strictly check the project patch** against the existing F2 candidate end state with `git apply --check --whitespace=error`; reject offsets and fuzz. Do not apply it to `work/mesa`.

### Task 2: Validate queue progress and simultaneous command buffers

**Files:**
- Modify: `tests/dxvk/vulkan/two-queue-arena/two_queue_arena.c`
- Modify: `tests/dxvk/README.md`
- Modify: `patches/README.md`
- Test: `tests/test_g615_shared_fixes.py`

**Interfaces:**
- Preserve bounded `two`, `sec`, and `host` modes and existing pixel validation; do not add unbounded loops.
- `sec` must execute the same `SIMULTANEOUS_USE` secondary concurrently on both queues.
- `host` must demonstrate independent progress while queue 0 waits on a host event.

- [ ] **Step 1: Replace the legacy submission-serialization source test** with the queue-local context/scratch and allocation-failure host regressions from Task 1.
- [ ] **Step 2: Run focused host regressions and confirm they pass; run the complete `tests/test_g615_shared_fixes.py` suite against the candidate via `PANVK_MESA_SOURCE=<candidate>`.**
- [ ] **Step 3: Document exact bounded build/run commands and expected PASS criteria** in `tests/dxvk/README.md`, and label the new patch as a draft in `patches/README.md`.
- [ ] **Step 4: Build the Android test binary using the existing NDK inputs.** Do not fetch or copy Mesa.
- [ ] **Step 5: Only after building the corrected ICD and verifying its hash, run `two`, `sec`, and `host` separately as bounded app-UID processes.** Require pixel verification and no timeout/device-lost. Do not run as root. If the exact candidate ICD is not already available in the approved app environment, record the device gate as blocked instead of transferring/installing it.

### Task 3: Review provenance and close the candidate

**Files:**
- Review: `patches/csf-v11/drafts/246-queue-local-prerast-arenas.patch`, `patches/README.md`, `tests/test_g615_shared_fixes.py`, `tests/dxvk/README.md`, and the two-queue harness.

**Interfaces:**
- Keep the patch a draft unless its exact applicability to the recorded patch-series end state is established.
- Do not update `sources.lock`, activate/apply the patch, transfer/install a driver, or commit without the required separate authorization and matching provenance.

- [ ] **Step 1: Review the full patch and direct-test diff** for complete arena/scratch coverage, queue/subqueue isolation, allocation failure, cleanup, memory accounting, secondary reuse, and no unrelated edits.
- [ ] **Step 2: Run strict applicability and `git diff --check`; reject offsets/fuzz and preserve every pre-existing staged change.**
- [ ] **Step 3: Report each gate as PASS, FAIL, BLOCKED, or NOT EXECUTED** with source identity, candidate patch-series state, build identity, and app/device context. Create no commit.
