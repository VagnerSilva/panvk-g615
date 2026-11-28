# F2: upstream overlap decisions

Status: decisions approved on 2026-11-27; implementation in progress.

Scope: Mesa `651a12d357cefc7ee30f53f6bed0422d51202040`, profile
`g615-v11-csf`, Android/Bionic and Linux/glibc on the Moto G86 Mali-G615 MC2.
The starting series has 199 patches. Its recorded ID,
`sha256:f0122de7c697cad131fb567344c5088d6531059254472e695c358f210f84c544`,
is the pre-F1 identity, not the identity of a rebased series.
See the [F1 measurements](../../../worklogs/mesa27-rebase/pin-candidates.md).
Earlier hardware evidence remains historical; none validates the new pin.

## Memory budget

Upstream: `79e749533b45adeb32f4db0013d716e08367429b`
(`panvk: Use common vk_memory_budget helpers`).
Affected patches: `csf-v11/056`, `229`, `235`, `241`; private BO counters
from `223` remain a prerequisite of the honest policy.

Confirmed at the selected pin:

- `src/vulkan/runtime/vk_memory.c` acquires/releases a shared, reference-counted
  budget by key. `vk_memory.h` tracks usage per heap, not a scalar
  `panvk_heap_budget::heap_used`.
- The common budget object does not cache available system memory.
  `vk_physical_device_heap_budget_from_system()` in `vk_physical_device.h`
  calls `os_get_available_system_memory()` on each query. The Linux path
  in `src/util/os_misc.c` reads `/proc/meminfo` each time.
- Upstream's PanVK allocation/free path uses
  `vk_memory_budget_add/sub(budget, 0, size)` and queries usage with
  `vk_memory_budget_used(budget, 0)`. It does not implement patch 241's
  private-BO accounting, configurable reserve or default 85% policy.
- Patch 235 identifies the actual Kbase character node with `fstat()`.
  Keep this key and its explicit failure checks when changing acquisition
  to `vk_memory_budget_acquire()`. Its diagnostic usage access and failure
  cleanup must also use the new API.

Recommendation: retain and port 056's 100 ms available-memory cache;
there is no upstream cache that justifies removing it. Port 229/235/241
onto the shared API without counting private BOs twice. Preserve 241's
default honest policy, Android 512 MiB / non-Android 256 MiB reserve,
85% estimate, `legacy` 90% path, headroom override and bounded conversions.
Do not treat the reserve as an actual LMKD watermark.
Retain explicit logging when a system-memory query fails.

Distinguishing tests: query at less than and more than 100 ms with a
controlled available-memory source; allocation/free accounting and sharing
by Kbase node; honest versus legacy with private BOs; available memory below
the reserve; zero/large reserve and headroom values. Update the existing
node-key regression in `tests/test_g615_shared_fixes.py` for the common API.
Device comparison remains an F6 gate, not a source-audit result.

Decision: approved on 2026-11-27. Preserve the cache and approved budget
policy while porting to the shared API.

## Tiler OOM

Upstream: `141f953e8c2de24e9bd2fd4fdb2a2db8653567b5`
(`panvk/csf: preserve FBDs across tiler OOM`).
Affected patches: `csf-v11/043`, `102`, `104`, `107`, `192`, `224`;
the initial Kbase queue port `csf/007` must preserve the upstream allocation.

Confirmed at the selected pin: the upstream change spans the queue,
command-buffer context, draw path and exception handler. It allocates
`oom_final_fbds` per queue, exposes it as `ir_final_fbds`, copies final-pass
descriptors on the first OOM, and leaves that array in `FBD_POINTER`.
This avoids overwriting reusable command-buffer FBDs. It is not a Kbase
tiler-heap renewal mechanism.

Downstream renewal has different responsibilities: account tiler work (043),
retain descriptors for in-flight heaps (102/107), pre-create a spare (104),
retire heaps only after completion and destroy them on the worker (192),
and bound sizes and the termination backlog (224).

Recommendation: keep both mechanisms with one owner for the upstream final
FBD allocation and matching failure/destruction cleanup. Preserve the
upstream OOM context, handler and pointer semantics while porting Kbase
initialization/renewal; do not add a second `ir_final_fbds` array. Do not
introduce a second renewal trigger in the OOM handler. Whether the combined
path renews twice is an unresolved runtime risk, not an observed failure.

Distinguishing tests: F6 `tess_perf` / `large_draw`, repeated submission of
a non-simultaneous-use command buffer after OOM, enabled-layer/multiview
FBD preservation, and bounded heap retirement. Record renewal events and
heap lifetimes, not only whether drawing succeeds.

Decision: approved on 2026-11-27. Preserve Kbase renewal and one upstream
final-FBD allocation with matching ownership and cleanup.

## Geometry

Upstream commits:

| Commit | Responsibility |
|---|---|
| `9b55e4ed88d7732d3184dbc6c18ae42a8b833469` | Compile geometry shaders |
| `1dea3b380c6582e27f5621a82922ca08534377c1` | Compile software VS for GS |
| `7c6969f82f78383f7d3293e4e0ff3f443f6250a7` | Basic GS draws |
| `b31acdb9c0f5e4805e0982632672aa122cf1cfca` | Indirect GS draws |
| `8135f7b94f1914db46c57abe734be804f89606b0` | GS primitive restart |
| `abb197d7545ead131078b077386a0c900fb68a6e` | GS/XFB behind driconf |
| `a2de3317a3e25b95b50a52f0d4578d3222d314e4` | Preserve cross-subqueue self-waits |

Affected `csf-v11` cluster: 018, 020, 021, 042, 044-048, 065, 066, 076,
078-082, 087-090, 093-097, 109, 112, 115, 119-121, 130, 132, 191, 193,
195, 196, 205, 213-216, 219, 236, 240.
Some contain shared draw/varying behavior; choosing an upstream GS path
does not justify dropping each entire patch.

Confirmed at the selected pin: `panvk_drirc_gen.py` defaults
`panvk_enable_gs_xfb` to false. In `panvk_vX_physical_device.c`,
`geometryShader` follows that option while `tessellationShader` is false.
Thus the pin's GS implementation is not evidence that upstream replaces
the project's tessellation implementation.

| Option | Behavior and trade-off |
|---|---|
| A | Keep downstream `gpu_prerast` GS/tessellation/XFB on v11; prevent the upstream GS path from also being selected there. Best preserves the existing path, but retains the largest downstream rebase burden. Preserve shared upstream compiler infrastructure and required synchronization fixes. |
| B | Use upstream GS; retain downstream tessellation/XFB. Reduce GS divergence, but explicitly separate shader selection, VS variants, descriptors, generated draws and cross-subqueue dependencies. Mixed GS/TES and XFB paths need fresh validation. |
| C | Use upstream GS/XFB and retire downstream geometry implementation. At this pin upstream advertises no tessellation; this option cannot preserve the existing tessellation contract without additional implementation or an explicitly approved loss of functionality. |

Recommendation: A for this behavior-preserving F2 rebase. B is a deliberate
migration that needs approval and new mixed-path coverage. Do not choose C
as though upstream already supplies tessellation.

Distinguishing tests: `device/gs-tess-primitive-id.c`,
`device/gs-viewport-depth.c`, `device/tess-conditional-regression.c`, and
PanProbe `geometry`, `tessellation`, `xfb`, `gs_viewport_depth`,
`vs_viewport_index`. Include indirect draws, primitive restart and
GS/TES combinations. Compile/link with implicit-function declarations
treated as errors and inspect symbols/call paths for duplicate or dead GS
implementations; symbols alone do not establish correct dispatch.

Decision: A, explicitly selected by the user on 2026-11-27.

## Related exposure gate

The new pin enables `EXT_descriptor_buffer` and its feature bits on v9+.
The pre-F2 `kbase-common/017-disable-unvalidated-extensions.patch` did not
hide it. The rebased prefix extends that patch to keep the extension and
corresponding feature bits disabled until F6 validates them. Do not infer
descriptor-buffer correctness from the later robustness patches.

## Validation and authorization

- Source comparison: PASS for the revision-bound observations above.
- Rebased-series strict replay: NOT EXECUTED.
- Android/glibc build and link: NOT EXECUTED.
- Functional, stability and performance on the new pin: NOT EXECUTED.
- No Mesa patch applied or rewritten as part of this decision record.
- User authorized a manual rebase with strict checks and application only
  in a new session-owned disposable copy, instead of `git apply --3way`.
  `work/` must remain untouched.
- User authorized updating `patchSeriesId` at series closure and creating
  commits that exclude the plans. This is not authorization to publish,
  run hardware tests, or claim runtime validation.

## Prefix implementation checkpoint

The first 38 patches have been strictly regenerated; the remaining series
still stops at `csf-v11/042`. A fresh-context review of the core prefix identified the upstream
instance-first extension-query signature at the Kbase call site. That fix
and the model API adaptation both have typed C regression tests that failed
before the fixes and passed afterwards.

The core build also exposed a plan dependency: model API adaptation was
originally in late patch 235, but Task 3 builds before that patch. Its
existing four-argument call was moved into 004 without changing model
selection policy; the obsolete duplicate hunk was removed from 235.
The per-node budget/cache/reserve port is still pending.

The initial v11 sequence is 018-025, 032 and 038-041. Its port preserves upstream
SW VS/GS infrastructure, gives downstream Poly lowering distinct names, and
retains the upstream WSI image field. Patch 021 must keep the required software
VS when `GPU_PRERAST` is off; the old downstream gate failed that typed C
regression, and the rebased gate passed all four debug/next-stage combinations.
Patch 025 permits the additional polygon variant in the prerast accessor.
Native/downstream GS selection for option A is still pending at 042, not
validated by compiling this initial sequence.

The official NDK r30 was downloaded with user approval into this session,
verified against the repository's checksum, and reused successfully.
The final production replay started with source tree
`120fdf57afc28a451a31ed4fa3578391752ac609`, verified equal to the tree at the
exact pinned commit. Snapshot staging uses `git add -f` so tracked upstream
Rust package files are not lost to upstream ignore rules.
The replayed `src/` matches the built source, excluding generated Python caches.

| Gate | Result | Evidence and scope |
| --- | --- | --- |
| Strict prefix replay | PASS | 38 patches without offset/fuzz; `strict-replay-38.log` |
| Complete series replay | FAIL | First unported patch: `csf-v11/042`; 161 patches remain |
| Host generators | PASS | 732 build steps, core-prefix sources |
| Android-only prefix build | PASS | NDK r30, AArch64, compiler target API 29, Meson Android API define 35, Kbase, Kraid enabled; 1100 steps |
| Android static validation | PASS | ELF64 AArch64, Bionic dependencies and defined ICD exports; `validate-binary.sh --abi android` |
| Android/X11 prefix build | FAIL | Missing late downstream XCB loader; not retested as a complete series |
| Typed C regressions | PASS | Extension dispatch, model selection and required software VS; all observed RED-to-GREEN |
| Core host suite with regressions | FAIL | 14/15; unchanged assertion expects four sync patches instead of six |
| Runtime-feature host tests | PASS | 23/23; policy tests, not GPU execution |
| Consumer-compatibility host tests | PASS | 12/12 |
| Package self-check | FAIL | Computed patch hash differs from the deliberately unchanged lock ID; no package qualification |
| Shared budget/XCB source fixture | BLOCKED | Requires later applied patches absent from untouched `work/mesa` |
| Full-series/glibc build, device, stability, performance | NOT EXECUTED | This is a partial source checkpoint, not a release |

The cumulative Android-only ICD has Build ID
`c0a8fab4f7ed3604bce972a87cefc85491d500bd` and SHA-256
`44bea186df53821abc746ca743f85717ec5b1954a8a42b50260c6bc4d250eecf`.
It remains in session storage and was not packaged, published or device-tested.
`sources.lock` retains the old series ID until complete replay and F2 closure.
