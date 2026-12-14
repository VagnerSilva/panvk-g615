# Patch families

Every patch file must carry a header:

```text
Purpose: ...
Source/Reference: <url + commit>
Tested GPU: ...
Tested Kbase UAPI: ...
Mesa base range: ...
Dependencies: ...
Validation test: ...
```

Directories:

- `common/` — upstream-safe fixes, build fixes, logging.
  Patch 021 replaces Android 017's platform-specific Kraid default with
  the pinned Mesa all-stage default shared by Android and glibc, retaining
  `PAN_USE_KRAID=0`, `1`/`all` and stage selectors.
- `android/` — Bionic/NDK build, Android WSI, gralloc/AHB interop.
- `kbase-common/` — pan_kmod/Kbase abstraction used by the G615 CSF build.
- `csf/` — CSF queue/group/register/bind/kick lifecycle (all CSF).
- `csf-v11/` — the active G615 architecture-scoped patches.
- `app-loader/` — generic ICD exports (`vk_icdGetInstanceProcAddr`,
  `vk_icdNegotiateLoaderICDInterfaceVersion`) coexisting with Android WSI.
  The G52 lesson: enabling Android WSI must not select the HAL-only symbol
  scheme and hide the ICD entry points.
- `wsi/` — swapchain/acquire/present/resize, acquire-present sync.
- `experimental-kbase-sync/` — historical directory name for the Mesa 27 G615
  sync updates promoted to the default series on 2026-11-24. Preparation
  appends exactly 002, 003, 004, 005 and the separately approved poll correction
  007 after `csf-v11/`; historical 001 has
  been removed and any unlisted patches remain excluded. `--with-kbase-sync` is retained for
  compatibility, not required. See the family README for user approval,
  validation results and the unresolved shutdown limitation.
  Draft 006 was discarded and is not a dependency of 007.

The historical `jm-v7-wip` patch files are not part of the selected Mesa 27
G615 series and have been removed from this tree. Its README and worklogs
remain historical records. The old universal tree cannot be reconstructed
from this checkout; the universal and v9 preparation scripts are retired.
The remaining 38 `jm-v9`/`jm-v7` patches have also been retired. Their
[inventory](../docs/engineering/g615-patch-inventory.tsv) records the shared
dependencies extracted into 235-240 and the evidence for dropping each
legacy implementation. Other architecture families are not selected.

The G615-only series contains 216 patches by default, including sync
002-005, 007 and 008. PanVK builds only v11 and checks the actual Kbase CSF context in
addition to the G615 product ID. The six replacement patches follow their
late v11 prerequisites: Kbase/model APIs (235), varying architecture (236),
EXEC/JIT and ION (237), build/discovery policy (238), XCB symbols (239), and
the shared draw-chunk instance cap (240).

The rebase to Mesa `651a12d357cefc7ee30f53f6bed0422d51202040` preserves
the main series through 241: no patch or feature is added or retired.
In particular, 049 retains its blocking query wait, 207/225 retain the BC
lazy/raw policy, and 230/232 retain sparse TLS backing and matching TSD strides.
Adaptations account for upstream shader variants, descriptor helpers, moved
utrace allocation and the public memory-budget API. Patch 236 preserves the
original exclusion of compute-lowered variants from varying-layout collection.
Historical test results in patch headers are not validation of the new base.

### Patch 251: shared software WSI option scope

Patch 246 placed `PANVK_WSI_SW_CACHED` and `PANVK_WSI_SW_DEFER_REPLY` helpers
inside the Android-only block even though the shared `panvk_wsi_init` calls
them on glibc. Patch 251 moves only those definitions into the common scope.
Defaults and runtime selection are unchanged; `PANVK_ANDROID_PRESENT_FENCE`
remains Android-only. Patch 246 is preserved.

`test_sw_wsi_options_compile_with_and_without_android` preprocesses the
applied source with and without `VK_USE_PLATFORM_ANDROID_KHR` and compiles
the resulting option helpers and their callers. The glibc build must also
run with X11 and Wayland enabled, not `--headless`. Neither this regression
nor a glibc build validates Android compilation or device presentation.

### Patch 252: BC precision defaults

BC emulation now defaults to decoded shadows without ETC2/EAC recompression
or AFRC storage. Previously, `PANVK_BC_MODE=exact` alone still allowed lossy
AFRC shadows. `PANVK_BC_MODE=lowmem` explicitly restores the lossy transcoder;
`PANVK_BC_AFRC=16`, `24` or `32` explicitly enables lossy RGBA8 shadow storage
where supported. Leave both options unset, or use `PANVK_BC_MODE=exact` and
`PANVK_BC_AFRC=0`, for the corrected defaults. Restart the loading process
after changing these options.

The controls are independent: `exact` disables BC recompression, but does
not guarantee lossless storage if AFRC is explicitly enabled. AFRC is not
used on transcoded lowmem shadows. AFRC accepts only complete numeric values
`0`, `16`, `24` and `32`, including equivalent base-0 forms such as `0x10`.
Leading/trailing whitespace, empty, malformed, negative, overflowing and
unsupported values warn and disable AFRC; they never wrap to another
coding-unit size. The option is validated once on the first decoded-shadow
query using Mesa's thread-safe `util_call_once`.
The result is immutable for the process, including an invalid/off result;
warnings are emitted once, not per image. Later environment changes require
a process restart. `util_call_once` provides the cheap atomic fast path after
the first initialization, so later shadow queries do not call C11 `call_once`.

This changes defaults, not feature exposure or decoding algorithms. Decoded
shadows can increase memory use; BC6H compact-format choices and existing
raw-copy policies are unchanged. Earlier patch headers remain historical.

The BC regressions in `tests/test_g615_shared_fixes.py` compile and execute
the actual applied mode-selection, AFRC parsing and shadow-layout helpers,
BC4/BC5 compact-format mappings, and modifier preference selection with
controlled eligibility. Each AFRC string runs in an isolated child process
with sixteen threads concurrently querying shadows. They verify one option
read/validation and at most one warning, cached behavior after an environment
change, CU 16/24/32, invalid input, hardware and cube guards, and
AFBC/tiled/linear fallback without AFRC. They do not exercise
GPU decoding or full image allocation/alignment. Device acceptance still
requires the supplied BC1/BC3
checks and `bc_decode.c` dumps verified by `bc_verify.py`, without relaxing
error tolerances. Recheck memory pressure separately before release.

The supplied BC252 retest identifies the previously generated ICD but ends
before BC checks. It does not establish BC fidelity or validate this revised
parser.

Run the host regression against an authorized disposable tree with the
complete series applied:

```sh
PANVK_MESA_SOURCE=/path/to/disposable/applied-mesa \
  python3 -B -m unittest discover -s tests -p 'test_g615_shared_fixes.py'
```

The dump verifier now rejects empty, incomplete, extra, non-float4 and
non-finite readbacks instead of reporting zero error. Its error units,
sRGB conversion and fidelity tolerances are unchanged. With the verifier's
Pillow dependency installed, run its host regressions:

```sh
python3 -B -m unittest discover -s tests/dxvk/vulkan/bc -p 'test_bc_verify.py'
```

### Patch 253: direct tessellation CPU setup

Patch 253 removes the one-lane `panlib_tess_setup_step()` compute dispatch for
direct, unconditional tessellation draws whose patches fit in one non-nested
chunk. Those setup values are fully known while recording and are written into
the command allocation; CS stores reset only the heap bottom and primitive
cursor on each execution, preserving reusable command buffers.

Zero-work, conditional, indirect, TCS-queried, nested, multi-chunk and
simultaneous-use command buffers keep the existing dynamic setup kernel. `PANVK_TESS_CPU_SETUP=0`
restores that path for the whole device.

On Moto G86 / Mali-G615 MC2, same-binary A/B runs preserved the pixel hash and
reduced the no-GS L1 256-draw workload from `107.8 us/draw` with the option off
to `91.3-91.8 us/draw` with it on. The functional validation completed
24/24 tessellation cases and 4/4 conditional-rendering cases with zero
mismatch. This patch does not claim a presentation FPS gain or long-run
stability.

The benchmark was additionally modified only in the disposable validation
workspace to compare the readback hash after every resubmission. Across 49
L1 frames and hundreds of reference frames, the same command buffer produced
the original hash every time. Command buffers with
`VK_COMMAND_BUFFER_USAGE_SIMULTANEOUS_USE_BIT` deliberately use the original
GPU setup path because their mutable tessellation state may overlap.

### Patch 258: Android present-wait exposure

Android `ANativeWindow_unlockAndPost` reports submission to SurfaceFlinger,
not confirmed presentation. Patch 258 therefore does not synthesize a
completed present ID. Android/Bionic builds stop advertising
`VK_KHR_present_wait`, `VK_KHR_present_wait2`, and their device features;
present IDs remain available. X11/glibc builds retain the implemented WSI
present-wait paths.

### Patch 259: Android SurfaceControl present completion

Patch 259 supersedes the temporary exposure restriction when included.
Android presents swapchain AHardwareBuffers through `ASurfaceControl`
transactions after the corresponding Vulkan fence has signaled and records the
completed present ID only from the transaction `OnComplete` callback. Ordered
pending-present records prevent an out-of-order callback from advancing the
completed prefix. Previous-buffer release fences are waited asynchronously,
retrying `EINTR`, before an image becomes acquirable again. Detached pthread
release workers avoid callback-thread waits; worker-creation and release-fence
failures poison the tracker and retain the acquired AHardwareBuffer reference
for conservative teardown. A bounded destroy path reparents the final
SurfaceControl layer away, drains callbacks and release waiters, and turns
unconfirmed drain failures into persistent tracker tombstones. Original
swapchain AHardwareBuffer references transfer to that tombstone before Vulkan
image and memory teardown. Image state distinguishes available, acquired and
compositor-owned images, while zero-time acquisition returns `VK_NOT_READY`.
The tracker, callback contexts and worker jobs retain independent references so
late callbacks do not access freed state.
`WaitForPresent` blocks on a monotonic condition until the ordered completion
or its timeout. SurfaceControl symbols are weakly resolved: on Android 29 or
newer systems where all required API 29 symbols exist, present-wait is exposed
and the SurfaceControl path is used. On older Android systems, the ICD keeps
the ANativeWindow compatibility path and does not expose present-wait. The
per-image WSI fence is the normal path. Its absence uses a logged global-idle
fallback, while a valid fence is always waited before SurfaceControl apply.
Patch 258 remains the safe stopping point if the SurfaceControl path is not
being shipped.
See
[the Moto G86 validation record](../worklogs/g615-dxvk/present-wait-259-moto-g86-2026-12-06.md).
The isolated PanProbe real-swapchain test passed v1/v2 and rapid-present
coverage in three fresh processes. FauxVulkanTest executes the extension but
still reports `wsi.present_wait` as failed. The 2026-12-13 dispatch probe
confirmed that direct PanVK reaches its valid Android callback and tracker, while
the Faux/adrenotools route reads `0xffffffffffffffff` from the swapchain
callback field and fails before entering the PanVK backend. This is retained as
an external wrapper-handle compatibility issue; no PanVK workaround was added.

### Patch 257: publish full Kbase ring before wait

Large Kbase submissions can exhaust the 64 KiB userspace queue ring before
the ordinary end-of-submit publication. Patch 257 publishes the current
`CS_INSERT` before waiting for ring reclamation, allowing firmware to consume
the emitted wrappers and advance extract/seqno. Small submissions retain their
single end-of-submit publication.

### Patch 260: wait for Kbase ring reclamation

Seqno completion does not prove that firmware has advanced `CS_EXTRACT` far
enough to reserve the next ring entry. After the PATCH257 publication, PATCH260
continues through the existing bounded, fault-aware wait path until both the
target seqno and the requested ring space are available. Once the seqno is
complete, the helper blocks on CS events rather than repeatedly polling the
already-complete CQS target. Other wait callers request no ring space and retain
their original seqno-only completion behavior.

### Patch 261: measured gpu_prerast arena sizing

Small direct draws no longer commit the 64 MiB gpu_prerast draw arena before
their first use. PATCH261 reserves a 2 MiB small arena when the exact VS and
GS record/index layout fits, and retains a separate 64 MiB arena for indirect,
nested or oversized draws. The selected GS layout is shared by the producer,
XFB, generated draw and viewport-run paths. A release-safe regression checks
that layout calculation is not hidden inside `assert()`.

Moto G86 validation covered `gs_viewport_depth`, `vs_viewport_index`, XFB and
FauxVulkanTest's 4096-CB submit. Three complete Faux runs reduced
`stress.vp_index_draw_memory` from 112834 to 38 KiB per extra draw.

### Patch 256: nested memory-map reference counting

Kbase retains each BO's CPU mapping for its complete lifetime, while PanVK
previously rejected a second Vulkan map of the same memory object. Patch 256
returns the cached address plus the requested offset and reference-counts
logical maps. Nested calls must retain the original placed/conventional mode;
a repeated placed map must use the same address. The backend is unmapped only
by the final Vulkan unmap. Reserve is accumulated until that final unmap so a
request from any nested reference is honored. The final backend operation is
transactional: reservation/unmap failure leaves `host`, `map_count`, mode and
reserve state intact for retry.

### Patch 255: masked MRT destination preservation

Patch 255 treats every non-full color mask, including zero, as a destination
read and keeps zero-mask MRTs in blend preparation. This emits a preserving
fixed-function no-op instead of omitting the attachment descriptor.

The regression extracts the actual `pan_blend_reads_dest()` helper and checks
mask zero, partial masks and full RGBA. Hardware acceptance is
`core.mrt_partial_kill`: RT1 must retain its value when its write mask is zero.

### Patch 254: push descriptor storage stride

Push descriptors count API descriptors, while combined image-sampler
descriptors may consume multiple hardware descriptors. On Valhall/YUV paths,
one combined descriptor can require three textures and three samplers. The
embedded push set and its meta save/restore buffers held only 32 slots even
though 32 pushed descriptors can require 192 slots, allowing writes outside
the allocated object.

Patch 254 sizes those three storages to the maximum expanded descriptor
count, retains the advertised 32-descriptor API limit, and checks the push
layout before writes. A host regression exercises all 192 slots with guards
on both sides and verifies the meta copy/restore path. Hardware acceptance
requires `push.max_combined_image_samplers` to return zero changed guard bytes.

Patch 241 enables private BO accounting in the default memory budget and
subtracts a configurable reserve before using 85% of the remaining available
system memory. `PANVK_MEM_RESERVE_MB` defaults to 512 MiB on Android and 256 MiB
otherwise. `PANVK_MEM_BUDGET=legacy` restores the previous 90% estimate without
the reserve or private BO accounting. `PANVK_MEM_BUDGET_HEADROOM_MB` remains
opt-in and can override the reserve-based estimate. The counters do not include
kernel-managed tiler heap growth; the reserve is not an LMKD configuration or
a proven reduction in kills. Strict replay and arithmetic checks do not replace
device validation.

### Patch 241: user-reported approval (2026-11-26)

The user approved keeping patch 241 in the default series after reporting this
`2_PICO_CARGA` comparison. Values are in MB as reported, not converted to MiB.

| Metric | Before (`legacy`) | Patch 241 (`honest`, 512 MiB reserve) | Change |
|---|---:|---:|---:|
| Peak MMAP | 2003 | 1550 | -453 (-22.6%) |
| Peak NATIVE | 131 | 96 | -35 (-26.7%) |
| Peak TOTAL PSS | 4218 | 3824 | -394 (-9.3%) |
| Peak SWAP PSS | 381 | 493 | +112 |
| Post-idle memory above baseline | -1 | 0 | Reported return to baseline |

The user also reported IRQ 436 at approximately 343/s versus more than 15000/s
before, with zero Vulkan failures or Tiler OOM in the observed run. The IRQ
comparison does not establish an isolated effect of patch 241.

In follow-ups on the same date, the user reported that the app closes normally
with the new driver, without hangs, and that the previously perceived heating
was no longer apparent. These observations are scoped to the reported run;
no temperature measurements were supplied, and they do not establish that
patch 241 alone fixed shutdown or reduced device temperature.

Trade-off: lower reported resident-memory demand, but more swap. Additional
paging can affect latency; no FPS or latency improvement was measured here.
Raw logs, exact device/kernel identity and binary hashes were not supplied
with this report, so these observations are user-reported evidence, not
agent-executed validation or release qualification.

`kbase-common/018` supersedes the unconditional physical backend build in
`kbase-common/002`: `panfrost-kmds` now controls both compilation and
registration. The Panfrost source remains available when virtio is enabled.
Changing this series changes its provenance; validate each affected target
independently.

Rules:

- Fail the build if a required patch does not apply (never continue after
  patch drift silently).
- No release from an unrecorded Mesa commit (`sources.lock` is normative).
- P3 rebase target: pinned Mesa in `sources.lock` (27.0.0-devel/main).

Historical Mesa 27 migration checkpoints (before JM retirement):

- Android patch 018 ports the native-buffer dma-buf fd search from historical
  `jm-v7-wip/0178` to the main series.
- CSF v11 backports 026-031 and 033-037 are already implemented in the pinned
  Mesa 27 base and are no longer part of the active series. This includes the
  indirect-draw FAU flush, v11 architecture cases, presentation extensions,
  modifier capability queries, and image compression controls.
- Patch 032 retains only the downstream optimal-only BC modifier restriction;
  its upstream modifier-query implementation is already in Mesa 27.
- Patch 187 retains only downstream Vulkan naming; Mesa 27's distinct
  G725/G925 model rows and feature-based selection are preserved.
- Before adding the G615-only filter, the `g615-v11-csf` series (218 patches,
  including JM v9/v7) passed `scripts/apply-patches.sh` without offsets or fuzz
  in a new detached worktree at `13baeb70c066a9f82d2bcfb29f06e4865212affa`.
  At that checkpoint the G615-only filter was `csf-v11/234`, immediately after 233 and before JM.
  That series strictly replayed as 224 patches, or 227 with opt-in
  Kbase sync 002-004. These checks prove applicability, not build or runtime.
- Ports preserve upstream poly heap state, Android external-format-resolve
  preprocessing, X11 event connections, named BO allocations, and TLS size
  copies. Fork handlers also acquire Mesa 27's queue `finish_lock` before the
  queue lock, following the upstream finish/teardown lock order.
- Historical device-test metadata in patches describes the earlier Mesa base,
  not validation of the Mesa 27 port.

Build validation checkpoint (isolated native Linux build, not Android):

- Meson setup with `-Dpanfrost-kmds=kbase` passed.
- Native `mesa_clc`, `vtn_bindgen2`, and `panfrost_compile` compiled after
  fixing the fork patch's explicit CPU-detection include and the buffer-texture
  lowering patch's architecture argument.
- `kbase_kmod.c` and `libpankmod_lib.a` compile with the seven-argument
  `pan_kmod_dev_init` call, allocator before operations, and explicit failure
  cleanup. The overlay supplies `kbase_sync_provider.h`.
- The provider is a non-DRM capability boundary, not a new GPU synchronization
  implementation: Kbase has no DRM syncobj handle namespace. Every syncobj
  operation reports `EOPNOTSUPP` and logs the unsupported operation; timeline
  callbacks remain NULL. No fake handles, DRM ioctls or success stubs are used.
  Existing PanVK `kbase_cpu_sync_type`, queue completion targets, software
  timelines and KCPU fence exports remain responsible for synchronization.
- Provider clones share an immutable table with an atomic reference count;
  finalizing the kmod owner does not invalidate a logical-device clone.
  Host tests cover allocation failure, concurrent clone/finalize, explicit
  unsupported errors and unchanged output parameters/fd ownership.
- The five surviving unlabeled `panvk_priv_bo_create` calls now pass descriptive
  labels. Calls subsequently converted to `panvk_priv_bo_create_kind` retain
  their existing labels; patch 205's context was refreshed for the arena label.
- A new detached Mesa worktree at the pinned commit replayed all 218 patches
  with `scripts/apply-patches.sh --profile g615-v11-csf` without offset or fuzz.
  That historical profile also applied jm-v9 023, whose tiler-heap call already had a label.
- The geometry-shader passthrough varying calls use `inputs.arch` for Mesa 27;
  patch 076's dependent context was updated. The viewport calls introduced by
  patch 090 were converted to `inputs.arch` by jm-v9 011; replacement 236 now preserves those calls.
- A fresh isolated replay applied all 218 patches without offsets or fuzz.
  Native Meson setup with Kbase passed using existing local Rust subprojects.
  `libpankmod_lib.a`, the v9 and v11 shader objects, and `libpanvk_v11.a` all
  compiled.
- The JM v9 query-kernel guards now include both the existing clear/copy
  kernels and the v9 pipeline-statistics kernel, without enabling the JM
  kernels for CSF. A fresh strict replay applied all 218 patches, and the
  generated headers and query objects were checked for v6, v7, v9, v10 and
  v11.
- Patch jm-v9 032 updates Kbase model selection and memory budget accounting
  for Mesa 27. The heap budget is keyed by the opened Kbase character device
  and released when physical-device initialization fails.
- A new isolated strict replay applied all 219 patches without offsets or fuzz.
  Native Meson setup with Kbase and the complete `libvulkan_panfrost.so` build
  passed. The Kbase sync-provider host test also passed. These checks do not
  establish Android compatibility or device behavior.
- Patch jm-v9 033 adds the Mesa 27 XCB event-connection symbols to the Android
  dynamic loader. A fresh strict replay applied all 220 patches, and an Android
  arm64 build with NDK r30 and the static binary checks passed. The resulting
  development ADPKG is not device-validated.
- Updating the recorded `patchSeriesId` and hardware queue/rendering tests
  remain open.
  The existing provenance identifier is not certification of this patch set.

Mesa 27 Large_Draw initializer correction:

- Common patch 020 defers shader-global initializer lowering until each libpan
  variant has a single entrypoint. The earlier multi-entrypoint pass consumed
  shared zero-array initializers into `panlib_fill` only. Tessellation kernels
  retained their copies without the source initialization.
- The affected `CHWTessellator` flags occupy bytes 32 and 33 of an 80-byte
  object. This is not a 64-byte TLS truncation: triangle `tess_gen` requires
  1,968 bytes and fused count/draw requires 3,520 bytes, rounded to 2,048 and
  4,096 bytes respectively. The pipeline correction preserves those sizes.
- Offline per-pass validation confirms all 80 shared source bytes are
  initialized in both specialized triangle kernels. The explicit two-flag
  diagnostic workaround is not included in the patch.
- The complete 221-patch profile replayed without offsets or fuzz on the pinned
  commit in an isolated worktree.
- The clean pipeline correction passed direct and indirect Large_Draw 8/8
  times at each of 64, 507, 508 and 70,000 patches on Mali-G615 MC2 / Kbase CSF
  1.21 (Android 16). No shader logging, explicit-flag workaround or debug sync
  was used. Full Large_Draw, its separate fan opt-in run (41 cases),
  tessellation, conditional tessellation and XFB standalone tests passed.
  These targeted tests do not establish full Vulkan conformance or validate
  Android presentation/AHB behavior.
- Rebuild the host `panfrost_compile` tool before regenerating libpan kernels.
  Reusing a host-tool cache keyed only by the upstream Mesa commit can retain
  the old compiler even when the patch series changes.

### Patch 266.1: private texel-buffer conversion flags

Patch 266 is preserved. Its follow-up, `266.1-sanitize-texel-buffer-conversions.patch`,
sorts after 266 and before 267. Common Panfrost load/store wrappers remove
`PAN_VA_BUF_CVT_SW_MASK` at emission, while the original conversion word remains
available to the RAW/SIGNED decisions. Ordinary integer loads and storage texel
loads/stores use these wrappers; the float32 path no longer masks locally.
Pre-Valhall LEA_ATTR conversions and generic LEA_TEX conversions retain their
original contract. No format classification, compatibility policy, compiler
backend, Kbase or UAPI changes are included.

Run the host regressions against a disposable tree containing 266 and 266.1:

```sh
PANVK_MESA_SOURCE=/path/to/disposable/applied-mesa \
  python3 -B -m unittest discover -s tests -p 'test_texel_buffer_bitcast.py' -v
```

The isolated C regression executes the actual wrapper bodies using a minimal
emission harness. Its original-266 control fails with
`load leaked metadata: 0x40412345`; the promoted 266.1 postimage passes.

`tests/texel-buffer-conversion.c` is a separate real-NIR diagnostic. Link it
against the same applied Mesa compiler, v11 format, NIR and utility libraries,
with their generated headers and build configuration; do not mix host and
Android archives.
It covers integer/storage load/store emission, the actual Kraid float-result
texture lowering, FLOAT/UNORM/SNORM conversion words and preserved metadata.
`--dump` prints pre-lowering, emitted and optimized NIR; assertions remain enabled
even when the linked driver libraries were built with `NDEBUG`.

```sh
PANVK_MESA_SOURCE=/path/to/disposable/applied-mesa \
PANVK_BUFFER_CVT_TEST=/path/to/texel-buffer-conversion \
  python3 -B -m unittest discover -s tests -p 'test_texel_buffer_bitcast.py' -v
```

Promotion evidence:

- The focused Python suite passes 8/8, including a red-green original-266
  control and seven real-NIR SINT/UINT, compatibility, FLOAT, UNORM and SNORM
  cases.
- A strict replay from the pinned Mesa base applies 001 through 266.1 without
  offsets or fuzz.
- The Android AArch64/Bionic ICD built successfully and passed ELF, dependency,
  export, package and SHA-256 checks.
- On Moto G86 / Mali-G615 MC2 / Kbase CSF 1.21, FauxVulkanTest
  `compat.texel_buffer_type_punning` passed using ICD
  `b443d069e87ed695c5b13624d5683f6607f76cbbfd562f16a6931ca62d340b7b`.
  The complete report retained unrelated failures for `wsi.present_wait` and
  `core.gs_side_effect_passthrough`; neither is attributed to 266.1.

Patch 266.1 is promoted as the approved correction for its texel-buffer
conversion path. Promotion does not certify the complete series, other
warnings or unrelated Faux checks.

Patch 265's hunks 2/3 were refreshed by changing only their declared positions
by +10 lines; their bodies, all other hunks, the Mesa base and dependencies
remain unchanged. The regression in `test_image_padding_policy.py` uses verbose
`git apply --check` output and rejects offsets/fuzz even when the command returns
success. Run it with `PANVK_PRE_265_MESA` pointing to a disposable tree applied
strictly through 264.

The fresh strict replay applies the complete series through 268 without
offsets or fuzz. Patch 267's `panvk_vX_device.c` hunk was refreshed from line
899 to 896; the patch body is unchanged.
