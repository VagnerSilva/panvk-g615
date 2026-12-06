---
name: fauxvktest-app
description: "Use to run and diagnose FauxVulkanTest on an ADB-connected Android device from the current environment. Covers app package/driver identity, UI-controlled validation, bounded logcat collection, isolated reruns, and report comparison without accessing private app databases."
---

# FauxVulkanTest on a connected device

Operate the installed `com.faux.vktest` application on the connected device.
This is an execution and evidence-collection skill, not a driver build skill.
Use the PanVK build/testing skills for provenance and source diagnosis.

## Non-negotiable boundaries

- Use the `adb` client available in the current environment. Prefer `adb` from
  `PATH`. Only when it is absent may the workflow fall back to a platform-tools
  installation already present in the environment, including an existing
  Windows `adb.exe` reachable through WSL interop.
- Do not search for, copy, inspect, or modify app databases, shared
  preferences, internal `/data/user` storage, or private package state.
- Do not use root, `run-as`, `su`, filesystem remounts, or direct writes to the
  app's private driver directory.
- Use the application's visible UI and exported Android activities only.
- Preserve the currently selected driver until the intended package is
  explicitly selected through the Drivers tab.
- Do not upload reports automatically.

## Establish the run

1. Resolve an existing client without installing or moving tools:

```sh
if command -v adb >/dev/null 2>&1; then
  ADB="$(command -v adb)"
elif test -x /mnt/c/Users/"$USER"/AppData/Local/Android/Sdk/platform-tools/adb.exe; then
  ADB=/mnt/c/Users/"$USER"/AppData/Local/Android/Sdk/platform-tools/adb.exe
else
  set -- /mnt/c/Users/*/AppData/Local/Android/Sdk/platform-tools/adb.exe
  if test "$#" -eq 1 && test -x "$1"; then
    ADB="$1"
  else
    echo "BLOCKED: no unique existing adb client available" >&2
    exit 1
  fi
fi
"$ADB" devices -l
"$ADB" shell getprop ro.product.manufacturer
"$ADB" shell getprop ro.product.model
"$ADB" shell getprop ro.build.version.sdk
"$ADB" shell getprop ro.hardware
```

2. Confirm the test app:

```sh
"$ADB" shell dumpsys package com.faux.vktest
```

Record `versionName`, `versionCode`, ABI, model, Android SDK and serial.

3. Confirm the custom-driver selection in the visible UI. Record the displayed
   package name, the ICD SHA-256 from the build handoff, and the expected
   `driverInfo`.

4. Confirm the screen is awake/unlocked before UI automation:

```sh
"$ADB" shell dumpsys window displays
```

If `mAwake=false`, `mShowingLockscreen=true`, or keyguard appears, stop and ask
the user to unlock it. Do not bypass the lockscreen.

## Drive the UI safely

Use resource IDs or freshly dumped bounds, never stale fixed coordinates:

```sh
"$ADB" shell uiautomator dump /sdcard/window.xml
"$ADB" shell cat /sdcard/window.xml
```

Map clickable nodes by their `text`, `content-desc`, `resource-id`, and
`bounds`. Tap the midpoint. Re-dump after every page transition.

Useful activities:

```sh
"$ADB" shell am start -W \
  -n com.faux.vktest/com.khronos.vulkan_samples.SampleLauncherActivity
"$ADB" shell am start -W \
  -n com.faux.vktest/com.khronos.vulkan_samples.validate.ValidateActivity \
  --ez autostart false
```

The installed UI does not expose a single-check intent. Each validation check
already runs in a separate process, so collect the whole bounded run and
analyze the focal case from it. Do not claim a single-case run when the app
ran the complete validation workflow.

## ADPKG import

1. Push the package to `/sdcard/Download`.
2. Open `Drivers > Adicionar driver (ZIP)`.
3. Select the `.zip` through Android's document picker.
4. Confirm the new package name and select it through the Drivers tab.
5. Verify the selection in the Run screen before launching validation.

Never copy the package into the app's private driver directory.

## Bounded collection

Create a task-local evidence directory. Record a local start timestamp before
launch and collect by that boundary:

```sh
START="$("$ADB" shell date +%s)"
"$ADB" logcat -d -v threadtime -T "MM-DD HH:MM:SS.000"
```

Derive the logcat time from the host only after confirming the device clock
offset. Keep complete logcat, UI summaries and report JSON separately.

Before forcing a process stop, inspect:

```sh
"$ADB" shell pidof com.faux.vktest
"$ADB" shell ps -A
"$ADB" shell dumpsys activity activities
```

Stop only the isolated FauxVulkanTest process with
`am force-stop com.faux.vktest`. Do not reboot, reset GPU state, clear logcat,
or kill system processes.

## Evidence to retain

For every run retain:

- device serial/model/SoC/Android SDK;
- app version and selected driver name;
- ICD build ID and SHA-256 from the package handoff;
- first and final UI summary;
- exact check verdicts and evidence;
- complete bounded logcat;
- whether a child process or tombstone appeared;
- command exit status or UI completion state.

Search extracted evidence for the focal test, crash signal, driver load path,
Mesa/PanVK identity, Kbase failure and `VK_ERROR_DEVICE_LOST`. A PASS requires
the expected checks and completed execution; an app launch or enumeration is
not a functional PASS.

## Analysis and handoff

Classify each run:

- `PASS`: focal test and all required evidence completed.
- `FAIL`: crash, timeout, device-lost, mismatch, or unexpected verdict.
- `BLOCKED`: unavailable prerequisite such as adb, unlock, loader/package, or
  required permission.
- `NOT EXECUTED`: optional gate not run.

Compare against a baseline only when the same app version, device, workload,
package context, and check are known. Do not infer a performance result from
one run or attribute a later child-process crash to the preceding check
without evidence.

Hand source-level diagnosis to [gpu-testing-profiling](../gpu-testing-profiling/SKILL.md)
and [panfrost-panvk](../panfrost-panvk/SKILL.md). Hand build/package
provenance to [panvk-build-validation](../panvk-build-validation/SKILL.md).
