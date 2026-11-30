# DXVK-only tests

This tree owns DXVK profile, Vulkan semantic, and DXVK Native validation. It
does not cover vkd3d-proton or other translation layers.

- `profile/` tests the checked-in DXVK 1.10.3, 2.7.1, and 3.1.1 requirements
  against a capability capture using `scripts/evaluate-dxvk.py`.
- `vulkan/` will hold focused Vulkan semantic tests as each DXVK blocker is
  implemented.
- `native/` contains the compile-tested early DXVK Native probe; runtime stays
  deferred until the same-ICD DX3 environment gate.

Run the current suite with:

```sh
python3 -m unittest discover -s tests/dxvk/profile -p 'test_*.py'
python3 scripts/evaluate-dxvk.py --select-version 3.1.1 --select-profile COMMON
```

The `large-draw` rasterizer-discard pipeline has a host-only stage regression
test. With a C compiler and Vulkan headers available:

```sh
tmp_dir="$(mktemp -d)"
cc -std=gnu11 -O2 -Wall -Wextra -Werror \
  -Wno-unused-parameter -Wno-unused-function -Iwork/mesa/include \
  tests/dxvk/vulkan/large-draw/test_discard_pipeline.c -ldl -lm \
  -o "$tmp_dir/test-discard-pipeline"
"$tmp_dir/test-discard-pipeline"
```

This checks pipeline construction with mocks; it does not execute Vulkan.

`vulkan/two-queue-arena/` checks that two graphics queues do not share the
device-wide gpu_prerast arena concurrently. Build it with the NDK and run it
on the device with a bounded timeout:

```sh
"$NDK_BIN/aarch64-linux-android35-clang" -std=c11 -O2 -Iwork/mesa/include \
  tests/dxvk/vulkan/two-queue-arena/two_queue_arena.c -ldl -pthread -o two_queue_arena
timeout 150 ./two_queue_arena ./libvulkan_panfrost.so two 20
```

Modes: `two` (one thread per queue), `sec` (both queues execute one shared
`SIMULTANEOUS_USE` secondary), `secvp` (the same secondary with GS-generated
viewport runs and two opposite-height viewports), and the controls `one` (single queue),
`plain` (no geometry shader) and `alt` (externally serialized). `host` checks
that a second queue completes an arena draw while the first queue waits for a
host-signaled event; it runs one iteration and 64 draws per queue:

```sh
timeout -k 3s 45s ./two_queue_arena ./libvulkan_panfrost.so host 1
```

In an authorized target environment, use a remote timeout that also terminates
the test process, and stop at the first fault or timeout. A run passes only
if every lane completes with no bad pixel; one pass is not stability evidence.
The host-only scheduling regression can be built with the same headers:

```sh
cc -std=gnu11 -O2 -Wall -Wextra -Werror \
  -Wno-unused-parameter -Wno-unused-function -Iwork/mesa/include \
  tests/dxvk/vulkan/two-queue-arena/test_host_progress.c -pthread -ldl -lm \
  -o test_host_progress
./test_host_progress
```

Its simulated failure cases intentionally print `FAIL` before the final
`PASS host-event progress mock cases=7 record=2`; this is not a GPU execution
test.

Current bounded Moto G86 evidence (Android 16, Mali-G615 MC2):

- Queue-private draft 246, ICD `05294e1f...`: `sec 20`, `two 5`, `alt 5`
  and `secvp 5` passed; `host 1` failed because no host-source GPU event wait
  was recorded.
- With separate event-wait draft 247, ICD
  `ee64daa77466c368fa8c096c0650b669bfbcda87a1ca3dba868f8e7830ee728d`:
  `host 1` and `secvp 2` passed with the final harness. The event test was
  not weakened. Other modes were not repeated on this binary.
- These runs do not establish exhaustive simultaneous-use coverage,
  long-run stability or Vulkan conformance. Exact patch dependencies,
  binary identities and remaining host-suite failures are recorded in the
  [246 header](../../patches/csf-v11/drafts/246-queue-local-prerast-arenas.patch)
  and [247 header](../../patches/csf-v11/drafts/247-host-event-gpu-waits.patch).

Use `--select-version` and `--select-profile` together. A selected `FAIL` or
`UNKNOWN` gate exits nonzero. Optimal profiles include every named
`*_optional` capability as a requirement; their recommendation rows remain
separate from baseline gates.

Profile `PASS` is not CTS or runtime proof. Generated evidence is stored in
`validation/g615-v11-csf/dxvk/DX1-REPORT.json`, `DX1-REPORT.md`, and
`evidence-ledger.json`. Existing `tests/dxvk-vkd3d/` guards remain authoritative
historical combined-plan tests.
