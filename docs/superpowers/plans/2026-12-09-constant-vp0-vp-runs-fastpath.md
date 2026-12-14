# Constant Viewport Zero VP-Runs Fast Path Implementation Plan (Atualizado)

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> superpowers:executing-plans to implement this plan task-by-task. Steps use
> checkbox (`- [ ]`) syntax for tracking.
**Goal:** Replace the unsafe PATCH263 bypass with a bounded, equivalent
constant-vp0 `vp_runs` implementation that is measurably faster without
changing passthrough state, topology normalization, run semantics, CSF
synchronization or shutdown behavior.

**Architecture:** Keep PATCH263 only as evidence and preserve it
unchanged. PATCH268 will first restore the full viewport passthrough contract,
then add a specialized GPU normalizer only for proved constant-zero GS draws
that fit in one workgroup (`panlib_1d(1)` for `KERNEL(64)`). Because initial
hardware runs of specialized variants produced empty draws while the scalar
control in the same workgroup preserved pixels, Task 4 is split into
**Task 4A (Dispatch, ABI and publication)** and **Task 4B (Parallel
normalization)** so address/ABI/visibility issues are proved before
re-enabling parallel phases. Every unproved, unsupported or large draw uses
the existing scalar `vp_runs` path.

**Tech Stack:** Mesa C/OpenCL, PanVK CSF v11, Kraid, Meson/Ninja, host C
differential tests, Python structural tests, FauxVulkanTest and bounded Moto
G86 runtime validation.

**Spec:** the PATCH263 investigation record at
`worklogs/g615-dxvk/gs-side-effect-latency-263-moto-g86-2026-12-07.md`.

## Global Constraints

- Mesa must remain pinned to
`651a12d357cefc7ee30f53f6bed0422d51202040`.
- The active target is `g615-v11-csf`, PAN_ARCH 11, Kbase CSF v11.
- PATCH262 remains frozen. PATCH263 is not modified retroactively.
- PATCH268 is a successor patch and contains every corrective source change.
- All Mesa edits are prepared in a disposable copy and represented by a
reviewable patch under `patches/csf-v11/`.
- Never apply a patch to `work/mesa/`; strict replay requires
`git apply --check --whitespace=error -v` with no offset or fuzz.
- No specialized path may bypass `gpu_prerast_vp_prepare()`,`gpu_prerast_vp_runs()`, viewport/depth-clamp upload, dirty-state refresh,`gpu_prerast_wait_compute()` or generated-draw preparation.
- The specialized kernel must not publish a valid header before every output
write is complete and visible to the existing compute-to-VT handoff.
- No performance claim is valid without same-input binaries, provenance
matching and at least three comparable measurements.
- No commit, release or publication is authorized by this plan.

## Vulkan, PanVK and Kraid Boundary

- Vulkan-visible behavior is unchanged. This is an internal implementation
optimization of the existing GS viewport-index normalization path, not an
application, engine or title-specific exception.
- PanVK owns the conservative NIR proof, launch eligibility, argument
preparation, viewport state, generated draw and CSF ordering.
- The libpan OpenCL kernel owns topology normalization, output indices and the
run header for a proven eligible input. It must not change descriptor,
pipeline-key or Vulkan API-visible state.
- Kraid owns no new logic in this patch. Existing GS/passthrough shader
compilation and its output are unchanged except for the NIR proof metadata
and restored passthrough decision. Any change to Kraid IR, code generation,
register allocation or shader keys blocks this plan and requires a separate
review.
- Kbase/CSF is reached only through the existing compute-to-VT handoff. The
specialized path must not introduce a new ioctl, queue primitive, CSF
scoreboarding rule or kernel memory object.
- All valid draws not covered by the conservative proof remain on the generic
Vulkan/PanVK path. No format, viewport count, dynamic state or engine
identity is used as an eligibility shortcut.

## Failure and Resource Contract

- Bounds and overflow are checked before any specialized dispatch for input
count, expanded output count, run count, global buffer capacity and local
scratch. Runtime kernel failure publishes only the invalid/overflow header.
- The specialized path adds no BO or persistent device allocation. Any
temporary host allocation or command-stream growth beyond the existing
`vp_runs` launch must be removed before approval.
- A source or runtime condition that cannot be proved fails closed by
selecting the generic kernel. Release builds must not rely on assertions
for user-controlled bounds.
- The patch must preserve RAW/WAR/WAW order of the existing GS producer,
normalizer and VT consumer. It must not weaken cache, memory or CSF
synchronization, and must not move work outside the existing lifetime of
the gpu-prerast arena.

## Review Focus

- `panlib_1d(1)` represents one workgroup; for `KERNEL(64)` this dispatches
1 workgroup of 64 work-items, never 64 workgroups.
- Primitive restart creates topology segment boundaries; all segment state
must be explicit, tested and independent between work-items.
- Strip and fan decompositions must preserve primitive-local parity, anchoring
and winding; differential tests must cover every supported topology.
- Header publication and memory visibility require separate in-kernel and
runtime evidence, not host-only assumptions.
- After the first barrier, every lane follows the same barrier sequence.
Failures set shared flags; they must never cause lane-selective early
return, loop break or skipped barriers.
- Eligibility is bounded by topology-expanded output, local-memory usage and
output/run capacities, not by input count alone.
- Record memory may be removed only for fields proved irrelevant by the
reference implementation; currently the viewport field is the candidate.
- PATCH263's NIR proof is untrusted until crash/isolation and its
source-shape cases are proved independently of performance.

### Task 1: Freeze the Scalar Reference Contract [PASS]
**Files:**

- Modify: `src/panfrost/libpan/tests/vp_runs.c`
- Read: `src/panfrost/libpan/vp_runs.cl`
- Read: `src/panfrost/libpan/draw_helper_vp.h`
- [x] **Step 1: Add deterministic topology vectors**
- [x] **Step 2: Add complete bytewise comparison (`compare_vp_runs_result()`) and canary checks**
- [x] **Step 3: Add 10,000 deterministic differential cases**
- [x] **Step 4: Prove scalar semantic boundaries (single run for constant viewport zero on nonempty output)**
- [x] **Step 5: Run the host reference test (`vp_runs ok`)**

### Task 2: Restore and Prove the PATCH263 Viewport Contract [PASS]
**Files:**

- Modify: `src/panfrost/vulkan/panvk_vX_shader.c`
- Modify: `tests/test_g615_shared_fixes.py`
- [x] **Step 1–5: Restore `scissor_clip_loc`, keep passthrough/compute handoff intact, validate Android ELF and verify return to launcher without emulation threads or ANR**

### Task 3: Validate the NIR Constant-Zero Proof [PASS]
**Files:**

- Modify: `src/panfrost/vulkan/panvk_vX_shader.c`
- Modify: `tests/test_g615_shared_fixes.py`
- [x] **Step 1–4: Enforce fail-closed NIR proof for constant scalar 32-bit zero viewport store across single raster stream and all `EmitVertex` paths**

### Task 4A: Freeze Failure State, Audit Dispatch/ABI and Prove Hardware Publication [PASS]
**Files:**

- Inspect/Modify: `src/panfrost/libpan/vp_runs.cl`
- Inspect/Modify: `src/panfrost/libpan/draw_helper_vp.h`
- Inspect/Modify: `src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c`
- Modify: `src/panfrost/libpan/tests/vp_runs.c`
**Interfaces:**

- Consumes: the scalar `vp_runs` launch (which preserved pixels in the same
workgroup) and the empty-draw variants from the blocked Task 4 attempt.
- Produces: verified ABI/address/visibility equivalence on hardware for a
minimal specialized dispatch before re-enabling parallel phases.
- [x] **Step 1: Freeze failure evidence and keep downstream stages blocked**

Preserve all variants and logs that produced empty draws (`KERNEL(1)`,
reduced LDS, global scratch, parallel and serial variants). Do not modify
`PATCH267`, do not generate `patches/csf-v11/268-optimize-constant-vp0-vp-runs.patch`,
and keep Tasks 5–7 blocked.
- [x] **Step 2: Audit dispatch grid, ABI arguments, addresses and buffer layout**

Confirm `panlib_1d(1)` with `KERNEL(64)` dispatches 1 workgroup of 64
work-items. Compare the working scalar dispatch against the specialized
dispatch across:

- workgroup count and work-item count;
- every kernel argument and its exact ABI slot/type;
- GPU addresses and byte offsets of header, runs, indices and scratch;
- sizes, alignments and pre/post-kernel buffer contents.
- [x] **Step 3: Separate publication, index write and VT pixel rendering**

Run a minimal hardware check mirroring a known scalar reference draw and
independently verify:

- **Header readback:** `index_count`, `run_count` and `overflow` match the
scalar reference after compute completion;
- **Indices and canaries readback:** emitted indices match and surrounding
canaries are untouched;
- **Rendered pixels:** VT output matches the scalar control draw without
empty draw, timeout or device loss.
- [x] **Step 4: Gate entry to Task 4B**

Proceed to Task 4B only when header readback, indices readback, canary
integrity, rendered pixels and compute-to-VT handoff all match the scalar
control on hardware.

Task 4A evidence: generated scalar and const0 argument records are both 88
bytes with identical offsets; `gpu_prerast_launch_vp_runs()` dispatches one
workgroup through `panlib_1d(1)` and the normal CSF FAU/precomp path. A
`KERNEL(64)` scalar control in that specialized dispatch preserved all focal
memory and pixel evidence, including 1024/1024 writes, zero wrong values and
the expected left-half color. This proves the specialized ABI, address path,
publication and VT handoff sufficiently to enter Task 4B. It does not prove
the specialized normalization algorithm.

### Task 4B: Prove the Smallest Equivalent Constant-VP0 Fast Path [PASS]
**Files:**

- Modify: `src/panfrost/libpan/vp_runs.cl`
- Modify: `src/panfrost/libpan/draw_helper_vp.h`
- Modify: `src/panfrost/libpan/tests/vp_runs.c`
- Test: `src/panfrost/libpan/tests/vp_runs.c`
**Interfaces:**

- Consumes: the verified ABI/publication contract from Task 4A and normal
`vp_runs` inputs.
- Produces: a direct draw of the already-normalized GS triangle list/strip
index stream and indirect draw, enabled only for the proved constant-zero
viewport shape. The rejected parallel-normalizer design is not delivered.
- [x] **Step 1: Define topology and memory contracts**

Define a reference formula for each supported restart-delimited segment:

Topology | Per-segment primitive state | Output vertices

points | current index | `length`

lines | position within each pair | `floor(length / 2) * 2`

line strip | previous index | `max(length - 1, 0) * 2`

triangles | position within groups of three | `floor(length / 3) * 3`

triangle strip | previous two indices and parity | `max(length - 2, 0) * 3`

triangle fan | anchor, previous index and local primitive index | `max(length - 2, 0) * 3`

Every primitive restart begins a new segment and resets all state. For a
triangle strip, parity starts at zero in every segment. For a triangle fan,
the anchor is the first vertex of that current restart-delimited segment,
never a vertex retained from an earlier segment or the draw as a whole. A
segment too short to produce a primitive emits zero vertices. Tests must
compare the resulting vertices and winding, not just counts.
- [x] **Step 2: Define bounded eligibility and reduce it to the existing GS layout**

Add constants for:

- maximum fast input-index count;
- workgroup size;
- required `reqd_work_group_size`, if the compiled kernel uses one;
- local scratch bytes for restart marks, segment identifiers, primitive
counts and prefix offsets.
Before dispatch, compute with overflow checks:

- maximum expanded output-index count from the topology table;
- required run capacity;
- total local bytes, including alignment, atomics and temporary prefix
storage;
- output-buffer and run-buffer capacity.
Eligibility must satisfy the compiled one-workgroup constraints:

Lsegments+Lprefix+Lscratch+Lalignment≤LavailableL_{\text{segments}} + L_{\text{prefix}} + L_{\text{scratch}} + L_{\text{alignment}} \leq L_{\text{available}}Lsegments​+Lprefix​+Lscratch​+Lalignment​≤Lavailable​

Test the exact input bound, the exact expanded-output bound, the exact
local-memory bound and the first ineligible value for each. Any one-past
case must select the generic kernel.

A specialized launch is eligible only when the compiler/driver contract
and the host dispatch agree on one workgroup:

- `local_work_size == validated_kernel_workgroup_size`;
- `global_work_size == local_work_size`;
- exactly one workgroup is dispatched;
- if `reqd_work_group_size` is present, it equals both;
- the size is within the compiled kernel's maximum and the device's
available local-workgroup limit.
Any mismatch, unsupported required-size query or uncertain device/kernel
limit is ineligible and selects the generic kernel.
- [x] **Step 3: Audit why a specialized planner/kernel is unnecessary**

Lane zero initializes the header to an invalid state before any output
work:

- `index_count=0`;
- `run_count=0`;
- `overflow=1`.
A workgroup barrier with local and global memory fences precedes all
subsequent phases. It makes the invalid global header visible before lanes
begin output processing.
- [x] **Step 4: Verify direct GS index output preserves restart and topology**

In parallel, mark primitive restart positions. Within the one workgroup,
perform a segmented inclusive scan and store the result in `__local`
memory. The scan may not depend on subgroup-wide operations: use a
workgroup-portable two-sided iterative scan (upsweep/downsweep or
Hillis-Steele) with one `barrier(CLK_LOCAL_MEM_FENCE)` between every read
and write phase. It gives every input index:

- segment ID;
- segment-local start;
- segment length;
- primitive count for that topology.
No arbitrary batch boundary is semantic. A batch always starts from a
complete restart segment or carries its explicit segment ID/start. Use a
`CLK_LOCAL_MEM_FENCE` workgroup barrier after producing every metadata
array and before consuming it in the next phase.

The phase computes a `failed` flag for invalid segment metadata but does
not return any lane. Empty, restart-only and malformed inputs continue
through the same scan and barrier sequence.
- [x] **Step 5: Preserve overflow and capacity checks before draw construction**

Compute each segment's decomposed primitive count and a prefix sum over
segments/primitives in `__local` memory. Store one `primitive_output_count`
per segment, then compute an exclusive prefix sum over those counts to
define `segment_output_base`; use an explicit workgroup-portable scan with a
barrier after each local scan step. Primitive `p` in segment `s` therefore
receives:

out_base(s,p)=segment_output_base[s]+p×vertices_per_primitive(topology)out\_base(s,p) = segment\_output\_base[s] + p \times vertices\_per\_primitive(topology)out_base(s,p)=segment_output_base[s]+p×vertices_per_primitive(topology)

Check every addition/multiplication for overflow and compare the final
count with the output buffer capacity. Any overflow sets a shared local
failure flag and stops emission. Add a local-memory barrier after counts
and another after prefix offsets so every emission lane observes completed
values.

"Stops emission" means the Phase 3 write predicate becomes false. It must
not terminate a lane, skip the remaining barriers or create a control-flow
divergence at any `barrier()` call.
- [x] **Step 6: Add direct triangle list/strip consumption with generic fallback**

Assign each decomposed primitive a stable output range. Generate vertices
with the existing topology helpers using:

- segment-local primitive number;
- segment-local primitive count;
- absolute segment input base;
- restart-reset parity;
- the first vertex of the current restart-delimited segment as fan anchor.
Each invocation writes only to its exclusive prefix-derived range.
Insert a `CLK_GLOBAL_MEM_FENCE` workgroup barrier after all global output
writes and before any finalization decision.

Every lane reaches the emission barrier, including lanes whose output
range is empty and every lane observing overflow. The conditional write
body is outside the uniform barrier control flow.
- [x] **Step 7: Preserve viewport-zero depth clamp and existing handoff**

After a combined local/global workgroup barrier, lane zero publishes:

- successful nonempty output: `index_count=n`, `run_count=1`,
one run `{viewport=0, first_index=0, index_count=n}`,`overflow=0`;
- successful empty output: all counts zero and `overflow=0`;
- any validation/limit failure: counts zero and `overflow=1`.
No consumer-valid header is written before this barrier. The existing CSF
compute-to-VT wait remains required after kernel completion; an in-kernel
workgroup fence does not replace cross-queue visibility.

Lane zero may publish only after the barrier. It never publishes from an
early-return or divergence path, and no lane may exit before the final
barrier.
- [x] **Step 8: Run differential, Faux and Nyushu hardware equivalence**

Reintroduce parallel stages incrementally (single segment without restart ->
segment metadata/restart -> prefix sum/overflow -> parallel emission ->
lane-0 finalization), comparing each stage against the scalar reference.
For `panlib_vp_runs_const0_n()` host reference model tests, run all Task 1
vectors and 10,000 fuzz cases bytewise against scalar `panlib_vp_runs_n()`
with canaries, exact-capacity, one-past-capacity and empty/restart-only/
overflow execution shapes.

Execution ruling: the planned parallel kernel was rejected after its
planner/emitter variants produced empty draws. Hardware and source tracing
proved the GS producer already exposes the required normalized restart-filled
triangle list/strip stream. PATCH268 therefore directly consumes that stream;
all unsupported shapes retain scalar `vp_runs`.

### Task 5: Preserve Generic Dispatch and CSF Handoff [PASS]
**Files:**

- Modify: `src/panfrost/vulkan/panvk_cmd_draw.h`
- Modify: `src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c`
- Test: `tests/test_g615_shared_fixes.py`
- [x] **Steps 1–5: eligibility, fallback, handoff, direct depth clamp and recording-shape validation complete**

### Task 6: Strict Patch Delivery and Android Validation [PASS]
**Files:**

- Create: `patches/csf-v11/268-optimize-constant-vp0-vp-runs.patch`
- Modify: `tests/test_g615_shared_fixes.py`
- Modify later only if required: `sources.lock`
- [x] **Step 1: Generate and inspect `git diff --binary --full-index`**
- [x] **Step 2: Strictly replay on a fresh P267 tree (`git apply --check --whitespace=error -v`)**
- [x] **Step 3: Host tests, structural tests, Android build and AArch64 binary validation**

### Task 7: Validate Equivalence, Performance and Stability on Device [PASS]
**Files:**

- Create: `worklogs/g615-dxvk/constant-vp0-vp-runs-268-<date>.md`
- [x] **Steps 1–7: control/candidate identity, functional gates, visibility and stability complete**

Final hardware evidence: exact candidate `11fc3c1e64d6`; Faux
`core.gs_side_effect_passthrough` passed 3/3 with 1024/1024 writes and zero
wrong values. GS times were 1871/1873/1982 us versus a 31452 us generic
median (94.0% reduction). Nyushu rendered and completed normal exit without
new Kbase timeout, device loss or ANR. Later frame-pacing work established
that ordinary Nyushu draws in the investigated scene do not enter the
PATCH268 GS path, so those results do not attribute general FPS variation to
PATCH268.