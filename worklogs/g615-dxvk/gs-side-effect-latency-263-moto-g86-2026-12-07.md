# PATCH 263 GS side-effect latency investigation on Moto G86

## Scope

This record covers the work performed after PATCH262 was finalized. The target
failure is `core.gs_side_effect_passthrough`, which is functionally correct but
fails the FauxVulkanTest latency limit. PATCH262 arena sizing, synchronization,
retention, OOM propagation and validation remain unchanged.

## Provenance

- Target: Moto G86 5G, Mali-G615 MC2, MT6878, Android 17 / SDK 37.
- Kbase UAPI: CSF 1.21, 4096-byte pages.
- Mesa base: `651a12d357cefc7ee30f53f6bed0422d51202040`.
- Profile: `g615-v11-csf`.
- PATCH262 commit: `bf82214c7b8ccd106d4bb490595df56319b852bb`.
- Current PATCH263 implementation commit:
  `d09f19f174f33a173fe6e0b72682f1fc2b74e861`.
- Patch:
  `patches/csf-v11/263-bypass-constant-gs-viewport-runs.patch`.

## Observed PATCH262 failure

`core.gs_side_effect_passthrough` writes the expected 1024 primitive values and
has zero wrong-memory values. The only failure is elapsed time:

| Run | No GS | GS | Test limit |
|---|---:|---:|---:|
| 1 | 1462 us | 26596 us | 19620 us |
| 2 | 1810 us | 30015 us | 23100 us |
| 3 | 1392 us | 30451 us | 18920 us |

The limit is dynamic (`10 x no-GS + 5000 us`), while the absolute GS cost is
about 25-30 ms. A historical PATCH261 run passed once because its no-GS baseline
was slower, but its absolute GS timing was still in the same range. This does
not demonstrate an arena-management regression.

## Discriminating experiments

The following disposable candidates did not resolve the latency failure:

- alternating between two compatible compact arenas;
- changing the VS-to-GS intermediate signal from `SYNC` to `WAIT`;
- removing a redundant `cs_wait_slots()` call;
- staging direct GS parameters on the CPU, which also regressed transform
  feedback and was rejected.

Removing arena acquire/release synchronization entirely disconnected the ADB
transport and was abandoned as unsafe. The resulting evidence excludes arena
selection and the tested synchronization changes as the primary cost.

## Candidate correction in PATCH263

The committed patch analyzes each geometry shader before its passthrough
variant is built. It accepts only a strict proof that every `EmitVertex` in a
single-block shader uses an explicit scalar constant viewport index zero on
the sole active raster stream. Dynamic, multi-block, multi-stream, incomplete,
non-zero and non-scalar cases retain the existing viewport-run path.

For the proven zero path, the unnecessary viewport-run post-processing pass is
bypassed. This is intentionally a focused fast path, not a change to arena
lifecycle, GS synchronization or general shader semantics.

A pre-review discriminator reduced the focal historical measurement from
28.939 ms to 2.222 ms on the same Moto G86. That candidate predates the
complete proof now required by PATCH263 and is therefore only causal evidence
for the viewport-run cost, not physical approval of the committed revision.

## Current diagnostic state

A diagnostic ICD was subsequently built from the disposable Mesa candidate
with a single shader-compilation log for:

- `work_reg_count`;
- local compute workgroup dimensions;
- workgroup merging flag;
- side-effect marker.

The ICD passed Android ARM64 static ELF/ABI validation and a package was pushed
as `P262-ALT-GSDIAG.zip`. FauxVulkanTest still displayed the older
`P262-ALT-CPUGS` selection when the hardware run was attempted, and the
execution did not produce valid diagnostic evidence for the new package. The
diagnostic instrumentation is outside the committed repository patch.

## Attention points

1. PATCH263 hardware revalidation is `NOT EXECUTED` for the corrected,
   proof-gated source. The historical 28.939 ms to 2.222 ms result must not be
   reported as validation of this exact revision.
2. The proof currently requires one CFG block, one active raster stream and an
   explicit constant zero store before every `EmitVertex`. Confirming this on
   the target focal shader is part of the hardware test: if the shader is not
   classified, the bypass will not run.
3. The `P262-ALT`/`P262-ALT-CPUGS` name collision in FauxVulkanTest made UI
   selection ambiguous. Future imports must keep unique names and verify both
   the visible selection and report `driver.library_sha256`.
4. The ADB/Windows executable path became temporarily unusable through WSL.
   No device reset, root operation, or unsafe retry was attempted.
5. The disposable Mesa candidate contains diagnostic-only changes and must not
   be used to regenerate PATCH263 without first restoring the committed source
   state.
6. The initial full-series replay failed before PATCH263 because PATCH260
   applied only with hunk offsets. The isolated continuation also showed stale
   PATCH261 coordinates. These were patch-series hygiene defects, not reasons
   to permit recounting or fuzz in the build workflow.
7. Build integration was subsequently repaired without changing the applied
   source deltas. PATCH260-263 were regenerated at their exact series
   position, and the downstream experimental Kbase-sync patches 002, 003,
   004, 005, 007 and 008 were refreshed after them. The patch files now carry
   strict unified-diff hunk coordinates.

## Status

- Root-cause localization: `PASS` for the viewport-run discriminator.
- Candidate source change: committed.
- Patch-series ID: `PASS`,
  `sha256:43bdebbc373402cb9bbf05ebbecc6f42623183d5d9ae4b45f26a4eaaeabc81f6`.
- PATCH263 SHA-256:
  `98e8b4cd9ed8118980a86bd90df222fc0f1e5850895054acdd463f816af1b99c`.
- Structural 19-test replay: `PASS`, 19/19.
- Strict full-series replay: `PASS`, 221 patches, no offset/fuzz rejection.
- CI workflow tests: `PASS`, 8/8.
- Build-series integration tests: `PASS`, 5/5.
- Android AArch64 build and ELF/ABI for the corrected proof-gated revision:
  `NOT EXECUTED` in this investigation.
- Functional FauxVulkanTest gate: `NOT EXECUTED`.
- PATCH263 performance gate: `NOT EXECUTED`.
- Full Vulkan conformance: `NOT EXECUTED`.
