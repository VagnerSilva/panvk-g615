# Fix: Nyushu frozen scene with `VK_EXT_extended_dynamic_state3` (`cb.attachment_count`)

- **Date**: 2026-12-01
- **Device**: Moto G86 5G (`MT6878`, `Mali-G615 MC2`, `PAN_ARCH=11`, Kbase CSF)
- **Workload**: Nyushu (`com.nyushu.androbench2`, `title_id=010097000BC10000`)
- **Mesa base**: `651a12d357cefc7ee30f53f6bed0422d51202040`
- **Profile**: `g615-v11-csf`
- **Patch**: `patches/csf-v11/242-set-cb-attachment-count-on-begin-rendering.patch`
- **Patch series ID**: `sha256:51d5e08a050a8d51a2ec781aa13969dc7b077d7082638e744db8eec58d886c61`

## Observed Symptom

Entering a specific 3D scene in Nyushu froze the displayed image while audio and
controller actions continued working normally, and exiting the scene restored
normal rendering. The same scene worked on the native Mali driver with identical
emulator settings.

## Diagnostic Evidence

1. **Presentation & GPU activity**:
   - `SurfaceFlinger --latency` on the app's `SurfaceView` BLAST layer showed
     frames advancing continuously at ~15–30 FPS (`desiredPresentTime`,
     `actualPresentTime`, `frameReadyTime`).
   - `GED gpu_utilization` was 92%–99% at 1047 MHz with ~1,894 Mali IRQs/s.
   - `dmesg` showed zero Kbase/CSF/MMU faults or GPU resets.
2. **Draw/feature telemetry (`panvk-scenediag`)**:
   - Inside the frozen scene: `prerast=0`, `tess=0`, `unhandled=0`,
     `normal~18k–23k/2s`, `disp~760–1140/2s`, `copy~350–440/2s`, `blit~32–40/2s`,
     `pres~32–40/2s` (`perr=0`), `fmask=0x7bff`.
3. **Feature bisection**:
   - `v3` (`PANVK_DEBUG_SYNC | NO_AFBC | NO_CRC | IMPLICIT_OTHERS_INV`): still froze.
   - `v4` (disable `EDS1/2/3` + `vertexInputDynamicState`, Kraid enabled): **worked**.
   - `v6` (`EDS1/2` enabled, `EDS3` + `vertexInputDynamicState` disabled): **worked**.
   - `v7` (only `EDS3` disabled): **worked**.
   - `v8` (`EDS3` enabled except `LogicOpEnable`, `ColorBlendEnable`, `ColorBlendEquation`, `ColorWriteMask`): **worked**.
   - `v9` (`ColorBlendEnable` + `ColorBlendEquation` enabled, `LogicOpEnable` + `ColorWriteMask` disabled): **worked**.
   - `v10` (only `LogicOpEnable` disabled, `ColorWriteMask` enabled): **froze**.

## Root Cause

In Mesa's `vk_graphics_state.c`, when `COLOR_BLEND_ENABLE`, `COLOR_BLEND_EQUATION`,
`COLOR_WRITE_MASK`, and `CB_BLEND_ADVANCED` are all dynamic,
`MESA_VK_DYNAMIC_CB_ATTACHMENT_COUNT` becomes dynamic and `vkCmdBindPipeline()`
skips updating `dyn->cb.attachment_count` for color pipelines. However, binding
any pipeline with no color attachments (such as a depth-only/shadow pass) sets
`dyn->cb.attachment_count = 0`.

PanVK never called `vk_cmd_set_cb_attachment_count()` in
`panvk_per_arch(cmd_init_render_state)` or
`panvk_per_arch(cmd_inherit_render_state)`. With `cb->attachment_count == 0`,
`fs_required()` in `src/panfrost/vulkan/panvk_cmd_draw.h` skipped the color
attachment loop, returned `false` (`get_fs() == NULL`), and dropped fragment
shaders for subsequent color passes in the command buffer.

## Fix

Call `vk_cmd_set_cb_attachment_count(&cmdbuf->vk, ...)` in:
- `src/panfrost/vulkan/panvk_vX_cmd_draw.c` (`panvk_per_arch(cmd_init_render_state)`)
- `src/panfrost/vulkan/csf/panvk_vX_cmd_draw.c` (`panvk_per_arch(cmd_inherit_render_state)`)

## Validation Gates

- **Provenance / Strict replay (`g615-v11-csf`, 200 patches)**: `PASS` (`git apply --check --whitespace=error -v` clean).
- **Build & ELF (`v11`, Android/Bionic, NDK `27.3.13750724`)**: `PASS` (`BuildID=c0fd09abd6bcc0ed8eeb4e25851193ca25d1a07c`, SHA-256 `0bcee057e54b15955eea79507fc5d5c5d342ea39d6dc31c0c1615a96da399ad8`, `validate-binary.sh --abi android` passed).
- **Hardware functional (`v11` on Moto G86, all `EDS3` features enabled)**: `PASS` (entering and exiting the previously frozen scene renders normally).
- **Whitespace (`git diff --check`)**: `PASS`.
- **glibc build**: `NOT EXECUTED`.
