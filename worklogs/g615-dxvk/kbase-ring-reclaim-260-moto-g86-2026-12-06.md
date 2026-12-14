# PATCH 260 Kbase ring reclaim validation on Moto G86

## Provenance

- Target: Moto G86 5G, Mali-G615 MC2, MT6878, Android 17 / SDK 37.
- Kbase UAPI: CSF 1.21, 4096-byte pages.
- Mesa base: `651a12d357cefc7ee30f53f6bed0422d51202040`.
- Profile: `g615-v11-csf`.
- Build: Android AArch64/Bionic API 29 with NDK r30.
- ICD Build ID: `71512e02c5b880195af3406b438a1ee4491d8e5e`.
- ICD SHA-256: `55e57a702dae663cb63d9a1c9d51a24ad86e47096bf834c9f5b87ba98a586b3a`.
- FauxVulkanTest selection: `Pankv-G615-ring260`.

## Functional validation

The same ICD was loaded through the FauxVulkanTest custom-driver path in three
fresh, complete validation runs:

| UTC | `stress.many_command_buffers_one_submit` | Evidence |
|---|---|---|
| `20261206T233810Z` | PASS | 1024/1024 sampled command-buffer writes landed |
| `20261206T234406Z` | PASS | 1024/1024 sampled command-buffer writes landed |
| `20261206T234811Z` | PASS | 1024/1024 sampled command-buffer writes landed |

Each report identified Vulkan `1.4`, driver name `panvk`, custom-driver selection
`Pankv-G615-ring260`, Build UUID `71512e02c5b880195af3406b438a1ee4`, and the
ICD SHA-256 above. Logcat contained no `VK_ERROR_DEVICE_LOST`, Kbase timeout,
CS error, or ring-reclaim failure for these executions.

## Status

- Provenance/static/ELF/package gates: `PASS`.
- Functional 4096-command-buffer gate: `PASS`.
- Intermittent-failure stability evidence: `PASS`, three fresh runs.
- Full Vulkan conformance: `NOT EXECUTED`.
- Other FauxVulkanTest failures remained separate: `wsi.present_wait`,
  `stress.vp_index_draw_memory`, and `core.gs_side_effect_passthrough`.
