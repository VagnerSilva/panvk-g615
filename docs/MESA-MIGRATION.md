# Behavior-preserving Mesa migration

## Purpose and baseline

This guide records the migration completed on 2026-11-30 and establishes a
procedure for future updates: adapt the existing series to the new Mesa
revision without using the rebase to add features, remove patches or change
driver policies.

Also read the [architecture guide](ARCHITECTURE.md),
[patch contract](../patches/README.md) and
[build guide](BUILD-POCO-X6-PRO.md). Moving to another Mesa revision requires
explicit authorization; the identifiers below describe this migration,
not authorization for another update.

| Input | Validated baseline |
|---|---|
| Source project revision, `main` | `9da328bc7ab87191f110babdc0ed949df575406c` |
| Working branch | `feat/update-mesa` |
| Previous Mesa revision | `13baeb70c066a9f82d2bcfb29f06e4865212affa` |
| Target Mesa revision | `651a12d357cefc7ee30f53f6bed0422d51202040` |
| Profile and interface | `g615-v11-csf`, PAN_ARCH 11, Kbase CSF |
| Selected series | 199 patches, through CSF-v11 241, and 11 overlay files |
| Compiled target | Android AArch64/Bionic, API 35 |
| Toolchain | NDK `30.0.16248370`, Clang 21.0.0, Meson 1.10.1 |

The profile does not imply a universal core count. The device used in this
investigation was a Moto G86, Mali-G615 MC2, Android 16, Kbase CSF 1.21;
do not reuse core masks or results from another device.

## 1. Freeze inputs before editing

1. Record the branch, HEAD, status, staged/unstaged changes and local files
   required for the build. Do not assume that exporting HEAD includes everything.
2. Preserve the working `main` series as the behavioral baseline.
   Record the **ordered** selection, including overlays and sync variants.
3. Record the source Mesa revision, authorized target, profile and
   `patchSeriesId`. Keep [sources.lock](../sources.lock) and the corresponding
   declaration in [AGENTS.md](../AGENTS.md) consistent.
4. Check whether the target commit already exists in the local Git object database.
   Do not download another Mesa copy or run `fetch-mesa.sh` on a checkout
   that must be preserved: that script can reset and clean files.
5. If the old base object is unavailable, state that limitation.
   This migration could compare patches against `main`,
   but could not reconstruct the old base locally.

The original `work/mesa` remains protected. Reuse its Git objects in a linked
worktree without editing, switching branches or resetting its files.
When available, use the project's approved worktree helper. This checkout
does not track it under `scripts/`; do not assume it exists.

Example setup for this migration's revision, from the repository root:

```sh
ROOT="$PWD"
TARGET=651a12d357cefc7ee30f53f6bed0422d51202040
RUN="$ROOT/build/validation/migration-651a12d"
MESA="$RUN/mesa"
test ! -e "$RUN" || exit 1
rtk bypass git -C "$ROOT/work/mesa" cat-file -e "$TARGET^{commit}"
rtk bypass git -C "$ROOT/work/mesa" worktree add \
  -b validation/migration-651a12d "$MESA" "$TARGET"
```

A branch alone does not isolate files. Every patch application requires
the authorization specified by the project and must take place only in
the disposable worktree.

## 2. Migrate contracts, not just patch applicability

For each patch, compare added/removed lines against the working baseline,
identify its producers and consumers, and distinguish:

- **Mechanics:** coordinates, blob hashes, context and formatting.
- **Compatibility:** upstream changes to signatures, structures, helpers
  or code locations, while preserving the downstream contract.
- **Behavior:** allocation, synchronization, limits, flags, options,
  accounting and error handling. Do not change these during this migration.

A previous migration may help locate new APIs, but must not be copied
wholesale: it may mix adaptations with policy changes.
Resolve conflicts according to the working series' contract, not the
smallest diff or the absence of compilation errors.

### Contracts preserved in this migration

| Patches | Invariant |
|---|---|
| 044 | Keep its pointer qualification fix in the original order |
| 049 | Keep blocking waits for query results |
| 094/196/240 | Keep instance limits and chunking dependencies |
| 095/114 | Keep the original point at which `VK_RENDERING_RESUMING_BIT` is cleared |
| 205 | Preserve arena commit policy, allocation and concurrency |
| 207/225 | Preserve BC lazy/raw policy and data invalidation |
| 215/218/220/221 | Preserve arena alternation, uploads and pool behavior |
| 228 | Preserve small utrace sizing on Kbase |
| 230/232 | Preserve sparse TLS backing and matching TSD strides |
| 241 | Preserve the approved memory budget behavior |

Do not remove a patch just because a hunk no longer applies. First establish
whether upstream has incorporated the **entire** contract, including Kbase
and GPU-prerast paths. If equivalence is only partial, adapt the existing
patch rather than discarding functionality.

### API adaptations that were actually required

- **Shader variants:** adapt per-variant layouts and inputs,
  preserve upstream variants and avoid `poly_nir_*` helper collisions.
- **GS/TCS/TES descriptors:** follow the reorganization of common helpers
  without losing GPU-prerast push descriptor preparation.
- **Memory budget, 223/235:** use `vk_memory_budget_acquire/release` and the
  public `vk_memory_budget_used` accessor without rewriting policy.
- **Utrace, 223/228:** follow the move to `panvk_utrace.c`,
  preserving the original accounting and sizing.
- **Varyings, 236:** exclude downstream variants whose NIR has already been
  lowered to compute from raster varying collection.
- **Kbase initialization, 004:** correct the argument order of
  `get_physical_device_extensions` to `instance, device`.
  The old order caused the type errors observed in the first build.

Do not add guards, locks, options or independent fixes merely because they
appear in another rebase attempt. A new issue needs its own scope
and evidence.

## 3. Regenerate and replay the complete series

Keep Mesa changes in reviewable patches within the existing families.
Generate diffs with `git diff --binary --full-index` from the isolated copy,
excluding build caches, `__pycache__` files and dependencies.

Before each isolated application, run
`git apply --check --whitespace=error -v`; reject offsets and fuzz even when
Git reports success. Do not fix failures by disabling these checks.
Update the metadata required by [patches/README.md](../patches/README.md)
without presenting historical results as validation of the new base.

Final review requires another clean worktree at the same target revision.
Apply through the official mechanism, using a manifest path that does not
already exist:

```sh
rtk bypass ./scripts/apply-patches.sh --profile g615-v11-csf \
  --mesa "$MESA" --series-manifest "$RUN/series-manifest.json"
rtk bypass python3 scripts/compute-patch-series-id.py --profile g615-v11-csf
```

The example assumes a clean `$MESA`, not the copy used for editing. After
any patch change, repeat the replay and update `patchSeriesId` in
`sources.lock`. Previous manifests become stale.
Use the official applier's recount fallback where applicable; never ignore
drift. Compare complete postimages, not just the number of applied patches.

In this migration:

- The selection and order of all 199 patches and 11 overlays were unchanged.
- All 11 overlays remained identical to the baseline.
- All 140 audited source/overlay files were identical between the final
  official replay and the source that was actually compiled.
- Added/removed lines in patches 049, 207, 215, 218, 219, 220, 221, 225,
  227, 229, 230, 231, 232, 240 and 241 remained identical to `main`.

This structural equality guards against migration drift; it does not
replace GPU execution.

## 4. Build and validate the exact binary

Use existing scripts, compatible native generators and Android dependencies
built with the NDK. Set absolute paths within an isolated environment;
do not use host libraries as target dependencies.

With `$MESA` already prepared and `$NDK` pointing to a complete NDK:

```sh
rtk bypass env MESA="$MESA" BDIR="$RUN/bionic" DDIR="$RUN/dist" \
  PANVK_JOBS=6 ./scripts/build-android.sh \
  --profile g615-v11-csf --api 35 --ndk "$NDK"
rtk bypass ./scripts/validate-binary.sh --abi android \
  "$RUN/dist/libvulkan_panfrost.so"
rtk bypass env PYTHONDONTWRITEBYTECODE=1 PANVK_MESA_SOURCE="$MESA" \
  python3 -m unittest discover -s tests -p 'test_g615*.py'
rtk bypass git diff --check
```

`HOST_TOOLS` can select previously validated native generators; do not point
it to Android executables. Use a new `BDIR` when changing the cross configuration.
Before retrying a failed build, preserve `$BDIR.log`, which the script overwrites.
For an API error, fix the existing patch, mirror the correction through a
checked patch in the build copy, then repeat the complete clean replay.

Check ELF64 AArch64, Bionic dependencies, ICD exports, API/NDK, Build ID and
SHA-256. An Android build does not validate glibc. Compilation does not prove
that the device reboot issue has been resolved.

## 5. Package and test without losing identity

For local testing, use the development packager rather than promoting the
candidate to a release:

```sh
OUT="$(rtk bypass mktemp -d "$ROOT/dist/adpkg-migration.XXXXXXXX")"
rtk bypass ./scripts/package-launcher-zips.sh \
  --so "$RUN/dist/libvulkan_panfrost.so" \
  --version v27.0.0-main241-651a12d-dev --only adpkg \
  --dev-name PanVK-G615-main241-651a12d-dev --outdir "$OUT"
```

Verify ZIP CRC, layout, `meta.json`, `VALIDATION.json`, `SHA256SUMS.txt`
and byte-for-byte equality between the packaged ICD and the validated binary.
This migration's package declares minimum API 35. Do not fabricate CI or
hardware evidence to populate metadata.

Before an authorized run, confirm the device and loaded ICD.
Stream bounded kernel/app logs to the PC in real time: a reboot may prevent
later inspection. Reuse collectors under [logs/](../logs/), do not clear
device buffers, and avoid strace, which interfered with the investigated
execution flow. Use small workloads, timeouts and one variable per experiment.
Follow [tests/README.md](../tests/README.md).

## 6. Results recorded on 2026-11-30

| Gate | Result and scope |
|---|---|
| Official replay | PASS: 199 patches, no offsets/fuzz |
| Source identity | PASS: 140 postimages compared |
| Host tests | PASS: 14 G615 tests |
| Android build | PASS: compilation and linking |
| Android ELF | PASS: AArch64/Bionic and ICD exports |
| Development ADPKG | PASS: integrity, metadata and identical ICD |
| Device test | PASS by user report: "everything worked" (translated) after ADPKG delivery |
| glibc build | NOT EXECUTED in this migration |
| CTS, extended stability and performance | NOT EXECUTED in this migration |

The report confirms the outcome observed by the user; no new logs, duration,
cycle counts or detailed results were supplied for independent auditing.
Do not extrapolate to other games, GPUs, ABIs or complete Vulkan validation.

Delivered candidate identity:

```text
patchSeriesId:
sha256:d56f032b21c084cc06b32cdceb7c8a880dee6fb79c9116f74956d52e3cfef175
ICD SHA-256:
fce356980f0820a6e7a611c32d5f7da00754868faafff9323e6879055005700e
ICD Build ID:
ace014a81230f2900323309b694cd51d28120f3d
ADPKG:
Pankv-G615-v27.0.0-main241-651a12d.adpkg.zip
ADPKG SHA-256:
709033a657d890309ff3f235306256bf9a553394ffec1dd14c14da1b5f16f967
```

Preserve patches, identities, the binary and logs outside temporary worktrees
before cleanup. Remove only worktrees, branches and builds created for this
validation, never original sources or environments from other investigations.
Do not create commits, publish or replace the system driver without authorization.
