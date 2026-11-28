# Mesa 27 pin candidate evaluation

Date: 2026-11-27
Source: [official Mesa repository](https://gitlab.freedesktop.org/mesa/mesa.git)
Current pin: `13baeb70c066a9f82d2bcfb29f06e4865212affa` (`27.0.0-devel`)

## Candidate provenance

Both candidates were fetched from the official `main` and verified to have the
current pin as an ancestor. Each reports `VERSION` as `27.0.0-devel`. The source
checkout in `work/mesa` was not modified; candidate worktrees were disposable
copies under `/tmp`. The shallow fetches were deepened until the old pin was
present and ancestry could be proven.

| Candidate | Commit date (UTC) | Commits after current pin | `src/panfrost/vulkan` | `compiler/kraid` | `compiler/bifrost` | `src/panfrost/lib` |
|---|---|---:|---:|---:|---:|---:|
| Current official `main` | `2026-11-27T22:37:45Z` | 986 | 49 | 12 | 10 | 2 |
| Previously measured candidate | `2026-11-27T20:32:13Z` | 978 | 49 | 12 | 10 | 2 |

The current `main` candidate is `651a12d357cefc7ee30f53f6bed0422d51202040`.
The previously measured candidate is
`b04ce90cac2825fc528c6b9f876746919d8e068a`. The eight intervening commits
change neither `src/panfrost/vulkan` nor `src/panfrost/vulkan/csf`; therefore
both candidates produce identical complete trial logs.

## Patch-series trial

The classifier used the live family order and experimental filter from
`scripts/apply-patches.sh` and evaluated the 199 selected patches. It retries
with `--recount` only after a normal check fails, reports offsets separately,
and identifies cascades when a strict failure names a file created by an
earlier failed patch. To rerun these historical candidates from shallow trees
after `sources.lock` advances, pass the original F1 base using
`--source-pin 13baeb70c066a9f82d2bcfb29f06e4865212affa`.

| Candidate | OK | OFFSET | FAIL | FAIL-CASCADE | Total |
|---|---:|---:|---:|---:|---:|
| `651a12d3` | 40 | 41 | 81 | 37 | 199 |
| `b04ce90c` | 40 | 41 | 81 | 37 | 199 |

Logs: [current main](./mesa-main-651a12d3-v5.log),
[b04 candidate](./mesa-b04ce90c-v5.log), and
[pinned baseline](./mesa-pin-13baeb70-v2.log). The two candidate logs are
byte-for-byte identical. The baseline is `OK=199`, with no offsets, failures
or cascades.

The earlier migration index recorded the same overall non-clean total
(118 patches) for `b04`, split as 91 conflicts and 27 cascades. This run's
classifier reports 81 `FAIL` and 37 `FAIL-CASCADE`: it checks the complete
strict diagnostic for a missing path from an earlier failed new-file patch,
including diagnostics that also contain other hunk failures. This is a
classification difference, not a change to the overall 40/41/118 result.
Of the 37 cascade statuses, 36 also include another `patch failed` file:line
and one is a missing-file-only cascade. Thus the status counts are disjoint,
but their causes overlap; there are 117 records with a hunk-failure location.
The retained log line records the first such location, not the full Git
diagnostic. Do not compare the `FAIL`/`FAIL-CASCADE` split directly with the
earlier report when estimating rebase effort.

## Top reported files for hunk failures

Counts include `FAIL` and mixed `FAIL-CASCADE` records whose first
`patch failed` diagnostic points to the file. They are counts of patch records,
not of all hunks within each patch.

| Patches | File |
|---:|---|
| 30 | `src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c` |
| 11 | `src/panfrost/vulkan/panvk_image.c` |
| 9 | `src/panfrost/vulkan/csf/panvk_vX_gpu_queue.c` |
| 7 | `src/panfrost/libpan/draw_helper.cl` |
| 6 | `src/panfrost/vulkan/panvk_vX_shader.c` |
| 6 | `src/panfrost/vulkan/csf/panvk_cmd_buffer.h` |
| 6 | `src/panfrost/vulkan/panvk_physical_device.c` |
| 5 | `src/panfrost/vulkan/csf/panvk_vX_cmd_buffer.c` |
| 4 | `src/panfrost/vulkan/panvk_vX_cmd_meta.c` |
| 4 | `src/panfrost/vulkan/csf/panvk_vX_physical_device.c` |
| 3 | `src/panfrost/vulkan/panvk_instance.c` |
| 3 | `src/panfrost/vulkan/panvk_device.h` |
| 3 | `src/panfrost/vulkan/csf/panvk_queue.h` |
| 2 | `src/panfrost/vulkan/panvk_physical_device.h` |
| 2 | `src/panfrost/vulkan/panvk_vX_device.c` |
| 1 | `src/panfrost/vulkan/panvk_instance.h` |

## Gate and decision

The measured compatibility result does not distinguish these two candidate
pins. The user selected the newest official `main` candidate,
`651a12d357cefc7ee30f53f6bed0422d51202040`, and authorized updating
`sources.lock`. `patchSeriesId` intentionally remains at its pre-F1 value
until the patch series is rebased in F2. This trial measures patch
applicability only, not a build or runtime behavior.
