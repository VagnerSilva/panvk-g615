# PATCH 259 Android present-wait validation on Moto G86

## Provenance

- Target: Moto G86 5G, Mali-G615 MC2, MT6878, Android API 37.
- Mesa base: `651a12d357cefc7ee30f53f6bed0422d51202040`.
- Profile: `g615-v11-csf`.
- Build: Android AArch64/Bionic API 29.
- ICD SHA-256: `92d87279b26c69064f06ef41250fdd2494e1f185d2af490081ed80376e5f97af`.
- Build ID: `34e8f289f9d0d321af6125f3992f31677e8cbbc6`.
- The validated ICD contains `libandroid.so` in `DT_NEEDED`.

## PanProbe

The side-by-side PanProbe package loaded the exact ICD above as its imported
driver. Three independent processes executed `swapchain_present_wait`:

| Run | V1 | V2 | Present-wait phase | Destroy phase | Result |
|---|---:|---:|---:|---:|---|
| 1 | 20/20 | 20/20 | 673 ms | 21 ms | PASS |
| 2 | 20/20 | 20/20 | 658 ms | 21 ms | PASS |
| 3 | 20/20 | 20/20 | 659 ms | 21 ms | PASS |

Every run enumerated `VK_KHR_present_wait` and `VK_KHR_present_wait2`, reported
both `presentWait` feature fields as true, completed with mismatch 0, and
destroyed the swapchain without timeout, crash, or device loss.

## FauxVulkanTest

The same corrected ICD changed `wsi.present_wait` from `unsupported` to an
executed `fail`. Logcat showed the app opening a `NativeSampleActivity` during
the broader validation workflow, followed by a sample-process abort whose
reported exception was `vk::SurfaceLostKHRError` from
`getSurfaceCapabilitiesKHR`. That result is retained for follow-up rather than
attributed to the PATCH 259 present-wait path.

PanProbe did not reproduce the failure: its isolated real-swapchain test passed
three times with the same driver identity and SurfaceControl present-wait
path.

## Status

- PanProbe functional gate: `PASS`.
- FauxVulkanTest focal gate: `FAIL`, investigation pending.
- Geometry/performance comparison: `NOT EXECUTED`.
