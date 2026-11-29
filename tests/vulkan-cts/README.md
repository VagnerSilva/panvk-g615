# Moto G86 BC format and host-image-copy CTS

This focused runner executes only the BC format-property and host-image-copy
cases listed in [`moto-bc-cases.txt`](./moto-bc-cases.txt). The list has 117
cases: 16 `format_properties`, 96 `image_format_properties`, and the five
host-image-copy properties/query cases. It is pinned to VK-GL-CTS 1.4.7.0 (`e272471311301a35aae6364def1a3f5ea35215f7`)
plus Mesa CI's Android platform backport `c60ca01d5bd437e610c9bf20c732fe0e923d3d43`
(local cherry-pick `3bf5011f9e3fbe38abcb3435985cc7212c6accda`). Recheck the list
and its expected counts when updating CTS.

The Android CTS platform supports `--deqp-vk-library-path`, so the runner
points it at a private adapter instead of changing Android's system
`libvulkan.so`. The [`panvk-icd-loader.c`](./panvk-icd-loader.c) adapter
negotiates the ICD interface and forwards `vkGetInstanceProcAddr` directly to
the explicitly selected PanVK library. A matching on-device smoke test
confirmed that this exact `dlopen`/`dlsym` path creates an instance and
enumerates the Mali-G615 MC2 as the test app UID. The adapter bypasses Android
system-loader driver discovery; these cases validate the selected ICD, not
Android loader integration.

Build `deqp-vk` for Android arm64 with NDK r30/API 35, and build the adapter for
the same ABI.
Then run from the repository root:

```sh
ANDROID_SERIAL=<moto-g86-serial> \
CTS_SOURCE_REV=<cts-commit-with-android-backport> \
tests/vulkan-cts/run-moto-bc-subset.sh \
  <path-to-deqp-vk> <path-to-panvk-icd.so> <path-to-panvk-icd-loader.so> \
  <expected-panvk-icd-sha256> <new-output-directory>
```

The runner refuses non-Moto-G86/arm64 targets, checks the ICD hash before and
after staging, runs as the debuggable `org.panvk.presenttest` app UID (not
root), limits the execution to 900 seconds, and preserves console output, QPA,
and identity metadata in the output directory. `CTS_PACKAGE` may select another
already installed debuggable test package; `CTS_TIME_LIMIT` may lower the
timeout. Do not treat `NotSupported` or warnings as a functional pass.
