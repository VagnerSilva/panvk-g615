# PATCH 261 gpu_prerast arena sizing on Moto G86

## Provenance

- Target: Moto G86 5G, Mali-G615 MC2, MT6878, Android 17 / SDK 37.
- Kbase UAPI: CSF 1.21, 4096-byte pages.
- Mesa base: `651a12d357cefc7ee30f53f6bed0422d51202040`.
- Profile: `g615-v11-csf`.
- Build: Android AArch64/Bionic API 29 with NDK r30.
- ICD Build ID: `dda832ccc143dee049a3323ead1ef2c6a61a1981`.
- ICD SHA-256: `6df5cc9115330496c08e1c3164935218c89ccbbdcf54b3de5e5e9a30f598a080`.

## Investigation result

The original 64 MiB arena exposed a fixed GS layout with offsets at 32 MiB and
40 MiB. Instrumentation found the actual small draw requirements below 1.8 MiB,
dominated by existing VS/poly/strip regions. The first compact candidate failed
because a layout calculation was evaluated only inside `assert()`. Release
builds therefore passed an uninitialized layout to GS, XFB and viewport-run
consumers.

PATCH261 computes the small GS layout unconditionally and propagates one
layout through producer, XFB, generated-draw and viewport-run paths. Direct
draws that fit use 2 MiB; indirect, nested and oversized work keeps the 64 MiB
arena. Both BOs remain alive until device destruction, preserving command
stream references.

## Functional validation

PanProbe isolated runs with the exact final ICD:

| Test | Result |
|---|---|
| `gs_viewport_depth` | PASS, mismatch 0, 171 ms |
| `vs_viewport_index` | PASS, mismatch 0, 274 ms |
| `xfb` | PASS, mismatch 0, 324 ms |

## FauxVulkanTest

Three complete runs selected `Pankv-6df5cc911533-arena` and reported the final
ICD SHA-256:

| UTC | `stress.vp_index_draw_memory` | Measured median |
|---|---|---:|
| `20261207T035808Z` | PASS | 38 KiB/draw |
| `20261207T040034Z` | PASS | 38 KiB/draw |
| `20261207T040251Z` | PASS | 38 KiB/draw |

`stress.many_command_buffers_one_submit` and
`core.gs_side_effect_passthrough` also passed in the complete runs. The
remaining Faux failure was the separately tracked `wsi.present_wait`.

## Post-review failure-path correction

Review identified an unhandled zero-layout Release path plus chunked and
tessellation edge cases. The final source now propagates layout failure as
`VK_ERROR_OUT_OF_DEVICE_MEMORY`, sends chunked draws to the 64 MiB arena,
short-circuits zero-work direct draws, and records tessellation arena OOM.

The corrected Android Release ICD was rebuilt and statically validated:

- Build ID: `1b65e08bfb6f1d7df4f9d29cab5079fcdb6a997b`.
- SHA-256: `2a54ee7480685a6205ded7225ac4c40d4bcf367eecb35ff948cd5b60878d3372`.

Hardware rerun of this exact post-review ICD was `BLOCKED`: the Moto remained
ADB `offline` after reconnect attempts. The three PASS runs above therefore
validate the compact-layout happy paths on the preceding candidate; the
post-review edge corrections are covered by source regression, NDEBUG
compilation and strict patch replay, but not device execution.

## Status

- Static/build/ELF/package gates: `PASS`.
- GS/ViewportIndex/XFB regression gates: `PASS`.
- Memory focal gate: `PASS`, 3/3, 38 KiB/draw versus 112834 KiB/draw baseline.
- Full Vulkan conformance: `NOT EXECUTED`.
