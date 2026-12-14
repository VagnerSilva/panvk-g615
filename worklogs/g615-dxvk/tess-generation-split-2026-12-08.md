# Tess generation split on G615 - 2026-12-08

## Scope

Independent optimization for `perf.tess_small_draw_cost` on Moto G86 /
Mali-G615 MC2, Mesa `651a12d357cefc7ee30f53f6bed0422d51202040`, Kbase CSF
v1.21, profile `g615-v11-csf`.

Patch: `csf-v11/267-split-small-tess-generation.patch`.

## Root cause

The default `panlib_tess_count_draw` Kraid variant fused count, draw
bookkeeping, and generation. On small direct draws its GPU work and register
pressure cost more than keeping count and generation as separate dispatches.
The separate generation dispatch also used `max_patches` as its grid even when
the direct draw contained fewer patches.

## Change

- Default `PANVK_TESS_FUSE_GEN_MAX` to `0`, retaining the environment override.
- Keep `PANVK_TESS_FUSE=1` count/draw fusion.
- Dispatch generation separately with a grid sized from the direct draw's
  actual patch count when it fits in one tessellation chunk.
- Preserve the capacity-sized grid for indirect and multi-chunk draws.
- Preserve the full `cs_wait_slots` dependency between count and generation.

Direct draws with fewer vertices than a patch or zero instances return before
grid construction. `ps` is clamped to at least one.

## Validation

| Gate | Result |
|---|---|
| Strict patch application over 001..266 | PASS; no offset/fuzz |
| Android incremental build | PASS |
| ELF AArch64/Bionic and ICD exports | PASS |
| PanProbe `tess_perf`, gs=0, L=1 | Median `89.5` to `73.7 us/draw`, five runs |
| Output hashes | Identical across the A/B runs |
| Faux `perf.tess_small_draw_cost` | WARN remains; `56.59/61.47 ms`, limit `39.11 ms` |

This optimization does not resolve the Faux warning. Further work is tracked
separately and must target the remaining Kraid/CSF work without changing this
patch's boundary.
