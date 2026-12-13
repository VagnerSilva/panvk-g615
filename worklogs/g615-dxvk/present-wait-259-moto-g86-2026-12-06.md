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

## FauxVulkanTest dispatch investigation (2026-12-13)

A diagnostic-only rebuild of the complete 266.1–268 series produced ICD SHA-256
`b25ff0d094a3430d6ab0ca08c3bd8383c0dbcc5c8d0bd5e42c18d935f497efd5` and Build ID
`0661016863988158fd0aa2f92ebb8eecb3effe64`.

PanProbe's direct-load route passed `swapchain_present_wait` again. Its 60 wait
calls reached the WSI entry point, a valid `panvk_android_swapchain_wait_for_present2`
callback and the PanVK Android backend tracker.

FauxVulkanTest loaded the same ICD through `adrenotools`, reached
`wsi_WaitForPresentKHR` once, and then read the swapchain callback field as
`0xffffffffffffffff`. The child process terminated with SIGBUS before entering
the PanVK Android backend.

This confirms that the direct PanVK present-wait path is functional for the
tested swapchain and that the first failing boundary is the Faux/adrenotools
swapchain handle. The working hypothesis is that the wrapper's
`VkSwapchainKHR` is not an unwrap of the object created by PanVK; the wrapper
source is unavailable in this repository, so that cause is recorded as a
hypothesis rather than a PanVK defect. No defensive offset-based dispatch or
Faux-specific workaround was added.

The temporary probe ICD, imports and side-by-side PanProbe package were removed
after the run. FauxVulkanTest was returned to the system driver.

## Status

- PanProbe functional gate: `PASS`.
- FauxVulkanTest focal gate: `FAIL` at the external wrapper boundary.
- PanVK direct present-wait dispatch: `PASS`.
- PanVK production change for the wrapper failure: `NOT REQUIRED`.
- Geometry/performance comparison: `NOT EXECUTED`.
