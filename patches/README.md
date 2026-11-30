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

The G615-only series contains 203 patches by default, including sync
002-005, 007 and 008. PanVK builds only v11 and checks the actual Kbase CSF context in
addition to the G615 product ID. The six replacement patches follow their
late v11 prerequisites: Kbase/model APIs (235), varying architecture (236),
EXEC/JIT and ION (237), build/discovery policy (238), XCB symbols (239), and
the shared draw-chunk instance cap (240). Patches 242-244 follow patch 241.
The checkpoint notes below predate the unified replay; current status is
recorded under "Unified Mesa 27 series".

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

### Patches 242-244: fallback and mutable BC fixes (2026-11-28)

- **242** preserves the original `firstInstance` when a direct draw cannot be
  lowered by `gpu_prerast`; an unexpectedly unlowerable split chunk reports an
  error instead of silently changing draw semantics. Source-backed host
  regressions and the cumulative Android build passed; GPU behavior was not
  tested for this patch.
- **243** applies BC image-format restrictions to the effective extended
  create/usage flags, including `flags2` precedence. Source-backed query
  regressions and the cumulative Android build passed; GPU behavior was not
  tested for this patch.
- **244** preserves raw blocks and creates a second decoded plane when a
  mutable BC4/BC5/BC6H image may be viewed with the opposite signedness.
  On the Moto G86, the alternate-view compute cases passed 6/6; BC4/5 and
  BC6H_SFLOAT passed the graphics checks, while BC6H_UFLOAT stayed within the
  test's 1/64 tolerance. The 1024x1024, 11-mip memory requirement increased
  from 2.33 to 3.95 MB for BC4, 4.53 to 7.67 MB for BC5, and 5.60 to
  19.04 MB for BC6H_UFLOAT in lowmem mode. These results are specific to the
  recorded Moto G86 run and do not qualify other GPUs.

Host image copy for emulated BC remains a known limitation, independent of
patches 242-244. On the Moto G86, VK-GL-CTS 1.4.7.0 (with the Mesa CI Android
platform backport) ran the focused 117-case list in `tests/vulkan-cts/` using
the ICD with SHA-256 `7f97b91f9376ac16e20ea759a5ff71334cec233d141a8bb8a02619cdc8dee4f0`.
All 16 BC `format_properties` and 96 BC `image_format_properties` cases
passed. The host-image-copy properties case passed; the two linear BC5/BC7
queries were `NotSupported` because linear tiling lacks sampled-image
support; both optimal BC5-SNORM and BC7-UNORM queries failed because
`VK_FORMAT_FEATURE_2_HOST_IMAGE_TRANSFER_BIT` (reported by CTS under its
`_EXT` alias) is absent. Totals: 113 passed, 2 failed, 2
`NotSupported`, 0 warnings. The QPA and complete console log are retained with
the run metadata outside the repository. CTS used the explicit-library-path
adapter in `tests/vulkan-cts/`, so this run validates the selected ICD, not
Android system-loader integration.

This confirms the Vulkan 1.4 conformance gap: PanVK reports `hostImageCopy`
and sampled-image support for emulated BC, but omits the required
`VK_FORMAT_FEATURE_2_HOST_IMAGE_TRANSFER_BIT`. The focused cases validate
property/query behavior only; they do not execute BC host-to-image or
image-to-host copies. Copy cases were outside the selected list, and CTS would
report them as `NotSupported` while the feature bit is absent.
Patches 242-244 do not change this behavior. Keep the BC feature bit disabled
until a separate patch implements the required host-transfer path end to end;
enabling the bit alone is not a fix. Since the BC formats are emulated, that
patch must first establish the required block conversion and layout handling.

## Unified Mesa 27 series (2026-11-29)

The canonical source is the exact tree of Mesa commit
`651a12d357cefc7ee30f53f6bed0422d51202040`, recorded in `sources.lock`.
The original unified F2 series replayed through `apply-patches.sh` with 202
patches and no offset or fuzz. Its driver/source paths match the tested F2
candidate; the candidate's 502 extra `subprojects/` files and 13 generated
Python bytecode files are local artifacts and are intentionally not in the
patch series. That tree passed `tests/test_g615_shared_fixes.py` 101/101 and the
exact-pin Android/Bionic API 29 build plus `validate-binary.sh`. The ICD is
ELF64/AArch64 with the required loader exports; Build ID
`b67ae55c31c2ca21c9cb5e328bf622819c85ca29`, SHA-256
`f2197ae180f7f4457f6cafca81a7895cc5f77dd3bb17a74d0ee2e1feaa78fff7`.
Package validation and runtime tests on this exact binary were not executed.
Earlier device smoke results refer to candidate ICDs and are not evidence for
this binary. Its recorded `patchSeriesId` is
`sha256:77a85cebde5e624304551cbca8a54d83b16cde4b2c97bee776b8a81e64eb4307`.

Patches 245-247 and 249 are active in the default series:

- [`csf-v11/245-indirect-attribute-replay.patch`](csf-v11/245-indirect-attribute-replay.patch)
  makes indirect attribute patching replay-safe, including `firstInstance=0`
  and 32-bit edge values. It is included before the experimental sync family;
  the complete ordered series, not an isolated patch, passed the host suite.
- [`csf-v11/246-queue-local-prerast-arenas.patch`](csf-v11/246-queue-local-prerast-arenas.patch)
  makes prerasterization/tessellation arena storage queue-local. The full host
  suite passed; the short Moto G86 candidate smoke covered `sec20`, `gs_direct`
  and `tess_direct`. Full simultaneous-use and Vulkan conformance remain open.
- [`csf-v11/247-host-event-gpu-waits.patch`](csf-v11/247-host-event-gpu-waits.patch)
  adds GPU waits for HOST-source events. The candidate passed the focused
  `host 1` and `secvp 2` device cases; mixed host/GPU event scopes remain
  host-tested only.
- [`csf-v11/249-glibc-default-to-kraid.patch`](csf-v11/249-glibc-default-to-kraid.patch)
  lets the G615 glibc build select Kraid by default without changing the
  separately configured host tools or the existing Android default.
  `PAN_USE_KRAID=0` remains available; glibc runtime validation is separate.
  The current series identity is recorded in [`sources.lock`](../sources.lock).

The geometry correction from
[`csf-v11/drafts/248-restore-v11-geometry-invocation-limits.patch`](csf-v11/drafts/248-restore-v11-geometry-invocation-limits.patch)
is folded into active patch 071: it exposes 64 invocations only on v11, keeps
32 on other v10+ architectures, and excludes v11 from the native-GS drirc
override. The 248 file is retained as a historical draft, not selected.

The 230 TLS-shrink correction is also active because it is part of the tested
F2 candidate. It is explicitly partial: it shrinks idle device-TLS BOs while
command buffers retain their references, but does not implement sparse
`MEM_ALIAS` backing or `PANVK_TLS_SPARSE`. It is not release qualification.
Patch 232 remains blocked and in `drafts/` because the sparse-alias VA,
lifetime, page-size and per-job stride contracts are not qualified. Patch 049
is retained as a diagnostic draft but is absent from the candidate series.
Patch 044 is retired; its const qualification is already present in the
rebased prefix.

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

## Historical checkpoint: Mesa 27 rebase (`651a12d3`) prefix

At the time this checkpoint was written, F2 was in progress, not a completed
series or a release input. The first
25 patches (`common`, `android`, `kbase-common`, `app-loader`, `wsi`, `csf`)
and the next 13 `csf-v11` patches (018-025, 032, 038-041) have been regenerated for
`651a12d357cefc7ee30f53f6bed0422d51202040`. Numbering, family order and
overlay order are unchanged; no patch has been retired.

The CSF queue port preserves upstream `141f953`'s final incremental-rendering
FBD allocation, context pointer and cleanup instead of replacing or duplicating
them. The Android WSI port retains the upstream `c11/time.h` include.
The Kbase initialization call now follows the upstream instance-first extension
API. The existing four-argument model selection adaptation moves from 235 to
`kbase-common/004` so the core prefix can compile against the model API;
235 retains its pending budget adaptations.
Patch `kbase-common/017` additionally hides descriptor buffers and their feature
bits until direct target validation; the new upstream default is not runtime
evidence.

The user selected geometry option A on 2026-11-27: preserve downstream
`gpu_prerast` GS/tessellation/XFB on v11, not a migration to upstream GS.
The memory-budget cache and approved reserve/legacy/headroom policy, Kbase
heap renewal, and approved sync series remain required. See the
[overlap decisions](../docs/engineering/mesa27-rebase/upstream-overlap-decisions.md).
Historical patch headers are not new-pin hardware validation.

The initial v11 port retains upstream SW VS and GS infrastructure, isolates
downstream Poly lowering names, preserves WSI image state, and keeps the
software VS available when required even without `GPU_PRERAST` debugging.
The latter has a typed C regression test with an observed RED-to-GREEN cycle.
The full option A geometry integration still requires the remaining GS/tess/XFB
cluster; preserving its shared infrastructure does not complete that integration.

The isolated prerast prototype also has a replay correction for indirect
instance-rate attributes: every execution derives the offset from immutable
vertex input state, including when `firstInstance` returns to zero. The
source-backed regression `test_indirect_attribute_offsets_are_replayable` in
[`tests/test_g615_shared_fixes.py`](../tests/test_g615_shared_fixes.py) observed
RED then GREEN. Six selected replay/arena host tests and compilation of the
changed v11 translation unit for Android/Bionic and Linux/glibc pass; no new
ICD link or device execution is established by these checks. This candidate
is not in the production patch series and does not fix or validate global
arena acquisition or simultaneous command-buffer use.

The candidate strict replay now applies through `csf-v11/063` on the pinned
`651a12d357cefc7ee30f53f6bed0422d51202040` tree. The refreshed 042 contains
ten PanVK driver files, drops three extra file diffs, and contains no generated
cache or subproject files. Both 042 and 043 pass strict replay and
`git apply --check --whitespace=error`; 045 also passes both checks after its
call signature and dependency were rebased. Patch 046 has also been rebased and
passes strict replay and `git apply --check --whitespace=error`. Patch 047 is
rebased to the exact post-046 tree and passes strict sequential application and
`git apply --check --whitespace=error`. Four source-backed host regressions
pass for non-fill side effects, native-GS routing and dynamic polygon-mode
variant selection. The focused `test_g615_raster_variant_preserves_downstream_gs`
passes on the patched tree.
Patch 044 was retired because its sole VS shader pointer `const` qualification
is already supplied by the rebased 018 and remains present after 043. Its
number is not reused. Patch 048 was rebased onto the post-047 feature expression
and now applies strictly without offsets or fuzz. Patches 050-054 and 056-060
were rebased over the cumulative prefix; 049, 055 and 061 also apply strictly
without changes. The 056 cache uses the upstream `vk_memory_budget` field and
logs a failed system-memory query. On the post-061 tree, four polygon-mode,
one cache/failure and four source-backed pipeline-statistics host tests pass.
Patch 062 places its opt-in vectorizer after robust access lowering and before
Valhall's SSBO size and resource-index lowering, so the generated size query
still sees the two-component resource. A source-backed ordering/cache-key test
passes, and its NIR and PanVK v11 objects compile in isolation for
AArch64/glibc. Patches 063 and 064 apply strictly without offsets or fuzz.
Patch 064 changes the dynamic fullscreen run to select all layers in the full
tiler descriptors; its focused source-backed regression test passes. Patch 065
was rebased over that prefix while preserving the geometry debug gate and native
GS routing. Strict replay and ten focused host regressions pass; five PanVK/CSF
v11 objects compile in isolation for AArch64/glibc. Patches 066-073 have also
been rebased over the cumulative prefix. The 066 merge preserves native-GS
routing when transform feedback is active. The 071 geometry invocation limit
is 64 only for v11; native GS retains the upstream limit and its drirc override
is excluded from v11. Focused host regressions pass for these paths, multi-draw,
empty-GS queries and the geometry feature gates. Selected v11 PanVK objects
and 066 OpenCL shaders compile in isolation with the existing AArch64/glibc
build's generated headers.

Patch 074 now ends the render context when an attachment-less pass suspends,
then clears `RESUMING` on the resumed pass so it can emit a context with its own
`rasterizationSamples`. Splitting an owned context also clears the inherited
context marker. The focused host regressions for sample-count changes and
attachment-less suspend/resume pass. Strict sequential replay from the 38-patch
F2 prefix through 074 passed, applying 042, 043 and 045-074 (044 remains
retired) with offsets and fuzz rejected; the resulting 074 source matches the
saved candidate. Prefix tree `120fdf57afc28a451a31ed4fa3578391752ac609`
matches the tree of pinned Mesa commit
`651a12d357cefc7ee30f53f6bed0422d51202040`.
Full-series replay was attempted and stopped at 075; after rebasing 075-077,
the cumulative replay reached the 078 drift. The 075 rebase preserves its
original additions and removals, and selected Kbase sync host tests and three
AArch64/glibc object compilations passed. Its KCPU export still has an
unresolved partial-enqueue rollback contract and the previously documented
sync_file limitations.

The 076 rebase reconciles the GS raster-variant selection and viewport push
uniform invalidation with the current prefix. Two stage-specific host tests
passed, as did four AArch64/glibc object compilations. The 077 rebase preserves
its original additions and removals; one stage-specific signal-scope host test
and six AArch64/glibc object compilations passed. Its temporary promotion of
instrumented CSG signals to SYSTEM is superseded by experimental sync 008,
which remains later in the selected series and has not yet been replayed on
this prefix.

The 078 rebase remains a candidate. Its VS-side-effects path can split a
triangle strip into overlapping vertex ranges: a source-backed host
diagnostic with six vertices and capacity four observes vertices 2 and 3 in
both chunks. The candidate runs the lowered VS for each chunk, so repeated
stores or atomics are a correctness risk; shader outputs may also depend on
atomic return values. Reusing the previous results or another correct
approach needs investigation before promoting this candidate. The host
diagnostic does not establish Vulkan conformance or device behavior.

These are partial validations, not full builds or runtime results. CTS and
device validation on this rebased prefix were not executed.
The recomputed interim `patchSeriesId` is
`sha256:4492de099a892491e5412ae66ad14412f0845cc37eb075b04e6d073b30e9b729`;
it is not promoted as the recorded series ID until full strict replay completes.

No full build or device validation was run for 047-073. The 057 CPU timer
frequency is not proof of the GPU timestamp rate on the target, 059's GPU waits
remain opt-in with known faults, and 060's 4-byte SSBO alignment is not yet
validated with the selected compiler. Full-series replay, build and device
validation remain open.
This checkpoint predates the completed strict replay documented above. Its
interim `patchSeriesId` and unrebased-series statements are historical; do not
use them as the current series status.

Validation at this checkpoint: strict 38-patch application, native host
code-generator build, Android-only compilation/link and static Android ELF/ICD
validation passed. The Android/X11 attempt failed to link because the XCB runtime
loader supplied by later v11 patches is not yet present in this prefix.
Host runtime-feature (23), consumer-compatibility (12) and three typed regression
tests passed. The core host gate still fails its unchanged four-versus-six sync
patch assertion; package self-checks fail the intentionally stale series ID.
No full-series, glibc, package or device gate is passed. See the
[checkpoint evidence](../docs/engineering/mesa27-rebase/upstream-overlap-decisions.md#prefix-implementation-checkpoint).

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
